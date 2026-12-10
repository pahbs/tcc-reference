"""Search the USGS declassified satellite imagery archive (CORONA and later) through the
EarthExplorer machine-to-machine (M2M) API.

Login needs a USGS ERS account with M2M access and an application token, kept in the
[USGS_M2M] section of the credentials file (username, token). The token is never printed.
Search results (footprints, dates, cameras, browse links) are public metadata, and the
declassified images themselves are public domain.
"""
import configparser
import json
import os
import re
import time
from pathlib import Path

import requests
from shapely.geometry import Point, shape

API = 'https://m2m.cr.usgs.gov/api/api/json/stable/'
UA = {'User-Agent': 'csda-rsr-client'}
CREDS = [os.environ.get('TCC_CREDENTIALS', ''), '~/my-private-bucket/credentials.ini', '~/code/credentials.ini']

# The three declassified collections in EarthExplorer, as a fallback if dataset-search finds none.
#   Declass 1 (corona2): CORONA, ARGON, LANYARD, 1960-1972; KH-4/4A/4B panoramic cameras, fore + aft (stereo)
#   Declass 2 (declassii): KH-7 surveillance and KH-9 mapping camera, 1963-1980
#   Declass 3 (declassiii): KH-9 panoramic cameras, 1971-1984
KNOWN = ['corona2', 'declassii', 'declassiii']
LABEL = {'corona2': 'Declass 1 (CORONA, ARGON, LANYARD)', 'declassii': 'Declass 2 (KH-7, KH-9 mapping)',
         'declassiii': 'Declass 3 (KH-9 panoramic)'}


class M2M:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update(UA)
        user, token = _creds()
        key = self._post('login-token', {'username': user, 'token': token})
        self.s.headers['X-Auth-Token'] = key

    def _post(self, endpoint, payload, tries=4):
        for i in range(tries):
            try:
                r = self.s.post(API + endpoint, json=payload, timeout=120)
            except requests.RequestException as e:
                err = str(e)
            else:
                if r.headers.get('content-type', '').startswith('application/json'):
                    j = r.json()
                    if j.get('errorCode') in (None, ''):
                        return j['data']
                    err = f"{j['errorCode']}: {j.get('errorMessage')}"
                    if j['errorCode'] not in ('RATE_LIMIT', 'SERVER_ERROR'):
                        raise RuntimeError(f'M2M {endpoint}: {err}')
                else:
                    err = f'HTTP {r.status_code}'
                    if r.status_code in (401, 403):
                        raise RuntimeError(f'M2M {endpoint}: {err} (account lacks M2M access, or not logged in)')
            time.sleep(5 * (i + 1))
        raise RuntimeError(f'M2M {endpoint}: {err}')

    def datasets(self):
        """The declassified collections: alias, title and date range."""
        found = {}
        for q in ('declass', 'corona'):
            for d in self._post('dataset-search', {'datasetName': q}) or []:
                found[d['datasetAlias']] = d
        if not found:
            for a in KNOWN:
                for d in self._post('dataset-search', {'datasetName': a}) or []:
                    found[d['datasetAlias']] = d
        return [{'alias': a, 'title': (d.get('collectionName') or '').strip(),
                 'start': _span(d)[0], 'end': _span(d)[1]} for a, d in sorted(found.items())]

    def scenes(self, dataset, lon0, lat0, lon1, lat1, start='1959-01-01', end='1985-12-31', page=500):
        """Every scene of `dataset` whose footprint meets the box (lon0, lat0, lon1, lat1)."""
        out, n = [], 1
        while True:
            q = {'datasetName': dataset, 'maxResults': page, 'startingNumber': n, 'metadataType': 'full',
                 'sceneFilter': {'spatialFilter': {'filterType': 'mbr',
                                                   'lowerLeft': {'latitude': lat0, 'longitude': lon0},
                                                   'upperRight': {'latitude': lat1, 'longitude': lon1}},
                                 'acquisitionFilter': {'start': start, 'end': end}}}
            d = self._post('scene-search', q)
            out += [scene_record(dataset, r) for r in d.get('results') or []]
            nxt = d.get('nextRecord')
            if not nxt or nxt <= n or len(out) >= (d.get('totalHits') or 0):
                return out
            n = nxt

    def logout(self):
        try:
            self._post('logout', None, tries=1)
        except Exception:
            pass


def _span(d):
    """(start, end) dates from a dataset's temporalCoverage: a dict, or a JSON list of two timestamps."""
    t = d.get('temporalCoverage')
    if isinstance(t, str):
        try:
            t = json.loads(t)
        except ValueError:
            t = []
    if isinstance(t, dict):
        t = [t.get('startDate', ''), t.get('endDate', '')]
    t = list(t or []) + ['', '']
    return str(t[0])[:10], str(t[1])[:10]


def _creds():
    for f in CREDS:
        c = configparser.ConfigParser()
        if f and c.read(os.path.expanduser(f)) and c.has_section('USGS_M2M'):
            s = c['USGS_M2M']
            if s.get('username') and s.get('token'):
                return s['username'], s['token']
    raise RuntimeError('No [USGS_M2M] section with username and token in the credentials file. '
                       'See historical/README.md for how to get an M2M application token.')


def scene_record(dataset, r):
    """One scene as a flat record: ids, date, camera, footprint, browse links and all metadata."""
    md = {m.get('fieldName'): m.get('value') for m in r.get('metadata') or []}
    browse = (r.get('browse') or [{}])[0] or {}
    date = (md.get('Acquisition Date') or (r.get('temporalCoverage') or {}).get('startDate') or '')[:10]
    date = re.sub(r'(\d{4})/(\d{2})/(\d{2})', r'\1-\2-\3', date)
    disp = r.get('displayId') or r.get('entityId')
    return {
        'dataset': dataset, 'entity_id': r.get('entityId'), 'display_id': disp, 'date': date,
        'camera': _first(md, 'Camera', 'Camera Type', 'Sensor'),
        'resolution': _first(md, 'Camera Resolution', 'Resolution'),
        'mission': _first(md, 'Mission'),
        'cloud': r.get('cloudCover') if r.get('cloudCover') is not None else _first(md, 'Cloud Cover'),
        'download': bool((r.get('options') or {}).get('download')) or
                    str(_first(md, 'Down Load Available', 'Download Available') or '').upper()[:1] in ('Y', 'T'),
        'thumb': browse.get('thumbnailPath'), 'browse': browse.get('browsePath'),
        'footprint': r.get('spatialCoverage'), 'metadata': md,
        'fore_aft': fore_aft(disp, md),
    }


def _first(md, *names):
    for n in names:
        if md.get(n) not in (None, ''):
            return md[n]
    return None


def fore_aft(display_id, md):
    """'fore' or 'aft' for a panoramic frame (KH-4, KH-9: stereo is a fore + aft pair from one pass), else None.
    Declass 1 ids carry the camera as DF (forward) or DA (aft), e.g. DS1105-2248DA008."""
    cam = str(md.get('Camera Type') or md.get('Camera') or '').strip().lower()
    if cam in ('f', 'fore', 'forward'):          # Declass 1: Forward / Aft; Declass 3: F / A
        return 'fore'
    if cam in ('a', 'aft'):
        return 'aft'
    if cam:                                       # Cartographic, Vertical, mapping cameras: not a fore/aft pair
        return None
    m = re.search(r'[AD]([FA])\d{3}$', display_id or '')
    return {'F': 'fore', 'A': 'aft'}.get(m.group(1)) if m else None


PASS_ID = [r'(DS[\d-]+?)[AD][FAV]\d{3}', # Declass 1: DS009031021DA020 -> DS009031021 (camera DF/DA/DV or AF/AA + frame)
           r'(D3C\d+-\d+)[FA]\d{3}',    # Declass 3: D3C1201-200083A003 -> D3C1201-200083 (camera F/A + frame)
           r'(DZB\d+-\d+)[A-Z]\d+']     # Declass 2: DZB1208-500152L001001 -> DZB1208-500152


def pass_key(display_id):
    """Mission and pass of a frame, from its id, so the fore and aft strips of one pass pair up."""
    for p in PASS_ID:
        m = re.fullmatch(p, display_id or '')
        if m:
            return m.group(1)
    return None


def covers(scene, lon, lat):
    fp = scene.get('footprint')
    return bool(fp) and shape(fp).buffer(0).contains(Point(lon, lat))


def season(date):
    """Snow-on with sun (Mar-May) shows dark crowns on snow with long shadows; summer (Jun-Sep) shows canopy."""
    try:
        m = int(date[5:7])
    except (TypeError, ValueError):
        return ''
    return 'snow, with sun' if 3 <= m <= 5 else 'summer' if 6 <= m <= 9 else 'autumn' if m == 10 else 'winter'


# ---- browse images placed on the ground, for viewing whole strips ------------------------------------------
# Declass 1 and 2 (CORONA etc., KH-9 mapping camera): USGS serves each browse image placed on the ground (WMS);
# it is fetched for the view window. Declass 3 (KH-9 panoramic): the browse image (~15 m pixels) is warped by
# matching its four corners to the frame's NW, NE, SE, SW corner coordinates (the image's top-left, top-right,
# bottom-right and bottom-left), as EarthExplorer overlays it. Neither corrects the panoramic distortion of these
# cameras, so placement is approximate (often off by hundreds of meters or more): for seeing a strip, not measuring.
CORNERS = ['NW', 'NE', 'SE', 'SW']
WMS = 'https://ims.cr.usgs.gov/wms.py'
WMS_MAP = {'corona2': 'declassi', 'declassii': 'declassii'}


def corners(md):
    """{'NW': (lon, lat), 'NE': ..., 'SE': ..., 'SW': ...} from the USGS metadata; None if missing."""
    norm = {re.sub(r'\s+', ' ', k.lower().replace('cormer', 'corner')): v for k, v in (md or {}).items()}
    out = {}
    for c in CORNERS:
        try:
            out[c] = (float(norm[f'{c.lower()} corner long dec']), float(norm[f'{c.lower()} corner lat dec']))
        except (KeyError, TypeError, ValueError):
            return None
    return out


def _get(url, f, params=None, timeout=(10, 180)):
    """Fetch url into file f (once); the file's path, or None if it fails."""
    if not f.exists():
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            r.raise_for_status()
            if not r.headers.get('content-type', '').startswith('image'):
                return None
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(r.content)
        except requests.RequestException:
            return None
    return f


def browse_array(url, cache):
    """The browse image as a grayscale array, cached in `cache` (outside the repo: KH-9 browse images are ~16 MB)."""
    import numpy as np
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    f = url and _get(url, Path(cache).expanduser() / url.rsplit('/', 1)[-1])
    try:
        return np.asarray(Image.open(f).convert('L')) if f else None
    except Exception:
        return None


def wms_array(dataset, layer, bbox, width, height, cache):
    """USGS's placed browse image of one frame over bbox (lon0, lat0, lon1, lat1): (gray, valid) arrays, or None."""
    import hashlib
    import numpy as np
    from PIL import Image
    p = {'service': 'WMS', 'version': '1.1.1', 'request': 'GetMap', 'map': WMS_MAP[dataset], 'layers': layer,
         'styles': '', 'srs': 'EPSG:4326', 'bbox': ','.join(f'{v:.5f}' for v in bbox), 'width': width,
         'height': height, 'format': 'image/png', 'transparent': 'true'}
    key = hashlib.md5(json.dumps(p, sort_keys=True).encode()).hexdigest()[:12]
    f = _get(WMS, Path(cache).expanduser() / 'wms' / f'{layer}_{key}.png', params=p)
    try:
        a = np.asarray(Image.open(f).convert('LA')) if f else None
    except Exception:
        return None
    return None if a is None else (a[..., 0], a[..., 1] > 128)


def _homography(src, dst):
    """3x3 projective transform taking the four points src to dst."""
    import numpy as np
    A, b = [], []
    for (x, y), (u, v) in zip(src, dst):
        A += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        b += [u, v]
    return np.append(np.linalg.solve(np.array(A, float), np.array(b, float)), 1).reshape(3, 3)


def _stretch(v, valid):
    """Each frame's own 2-98 % range to 0-1, so neighboring frames match in brightness."""
    import numpy as np
    x = v[valid]
    if x.size < 100:
        return None
    lo, hi = np.percentile(x[:: max(1, x.size // 200000)], [2, 98])
    return (v.astype(np.float32) - lo) / max(hi - lo, 1)


def strip_mosaic(frames, lon, lat, ns_km, ew_km, cache, res_m=None, max_px=3000, edge=0.06, border_km=1.5,
                 center_km=(0, 0)):
    """Place the browse images of `frames` (records with dataset, entity_id, metadata, browse, geometry) on one
    grid centered on (lon, lat), `ns_km` tall and `ew_km` wide, north up, in km from the point. Each frame is
    stretched to its own brightness range; where frames overlap, each pixel comes from the frame it lies most
    centrally in. Film edges are left out (`edge`: share of a KH-9 frame along the track; `border_km`: the
    border USGS draws around Declass 1 and 2 frames). `center_km` (east, north) moves the grid's center away
    from the point (to view a strip that is shifted to line up with another).
    Returns (image with NaN outside the frames, extent (x0, x1, y0, y1) in km, pixel size in m), or None."""
    import numpy as np
    from scipy.ndimage import binary_erosion, binary_fill_holes
    from pyproj import Transformer
    from scipy.ndimage import map_coordinates
    from shapely.ops import transform
    aeqd = f'+proj=aeqd +lat_0={lat} +lon_0={lon} +units=km'
    to_km = Transformer.from_crs(4326, aeqd, always_xy=True)
    to_ll = Transformer.from_crs(aeqd, 4326, always_xy=True)
    pan = [f for f in frames if f['dataset'] not in WMS_MAP]
    imgs = {f['entity_id']: browse_array(f['browse'], cache) for f in pan}
    if res_m is None:   # Declass 3: the browse's own pixel size; Declass 1 and 2 browse images are coarse (~50-300 m)
        nat = []
        for f in pan:
            c, im = corners(f['metadata']), imgs[f['entity_id']]
            if c is not None and im is not None:
                (x0, y0), (x1, y1) = to_km.transform(*c['NW']), to_km.transform(*c['NE'])
                nat.append(np.hypot(x1 - x0, y1 - y0) * 1000 / im.shape[1])
        res_m = float(np.median(nat)) if nat else 50.0
        res_m = max(res_m, max(ns_km, ew_km) * 1000 / max_px)
    r = res_m / 1000
    cx, cy = center_km
    xs = cx + np.arange(-ew_km / 2 + r / 2, ew_km / 2, r)
    ys = cy + np.arange(ns_km / 2 - r / 2, -ns_km / 2, -r)
    X, Y = np.meshgrid(xs, ys)
    out = np.full(X.shape, np.nan, np.float32)
    best = np.zeros(X.shape, np.float32)
    LON = LAT = None
    for f in frames:
        if f['dataset'] in WMS_MAP:   # USGS-placed image over the window, sampled onto the grid
            if LON is None:
                LON, LAT = to_ll.transform(X, Y)
                bbox = (LON.min(), LAT.min(), LON.max(), LAT.max())
                W, H = min(2 * X.shape[1], 4000), min(2 * X.shape[0], 4000)
                ci = ((LON - bbox[0]) / (bbox[2] - bbox[0]) * (W - 1)).round().astype(int)
                ri = ((bbox[3] - LAT) / (bbox[3] - bbox[1]) * (H - 1)).round().astype(int)
            got = wms_array(f['dataset'], f['entity_id'], bbox, W, H, cache)
            if got is None:
                continue
            g, valid = got[0][ri, ci], got[1][ri, ci]
            inside = binary_fill_holes(valid)                     # USGS leaves pure white (snow, ice) transparent
            g = np.where(valid, g, 255)
            valid = binary_erosion(inside, iterations=max(1, int(border_km / r)))
            g = _stretch(g, valid)
            if g is None:
                continue
            fx, fy = transform(to_km.transform, f['geometry']).centroid.coords[0]
            wgt = 1 / (1 + np.hypot(X - fx, Y - fy))           # nearest to the frame's center wins
            ok = valid & (wgt > best)
            out[ok], best[ok] = g[ok], wgt[ok]
        else:                          # warp the browse image by its four corners
            c, im = corners(f['metadata']), imgs.get(f['entity_id'])
            if c is None or im is None:
                continue
            h, w = im.shape
            M = _homography([to_km.transform(*c[k]) for k in CORNERS], [(0, 0), (w, 0), (w, h), (0, h)])
            d = M[2, 0] * X + M[2, 1] * Y + M[2, 2]
            u = (M[0, 0] * X + M[0, 1] * Y + M[0, 2]) / d
            v = (M[1, 0] * X + M[1, 1] * Y + M[1, 2]) / d
            wgt = np.minimum(v, h - 1 - v) / h - edge            # 0 at the film edges along the track
            ok = (u >= 0) & (u <= w - 1) & (wgt > best)
            if ok.any():
                raw = map_coordinates(im, [v[ok], u[ok]], order=1)
                lit = raw > 6                                     # leave out the black film border
                val = _stretch(raw, lit)
                if val is None:
                    continue
                idx = np.flatnonzero(ok)[lit]
                out.flat[idx], best.flat[idx] = val[lit], wgt.flat[idx]
    if not np.isfinite(out).any():
        return None
    return out, (xs[0] - r / 2, xs[-1] + r / 2, ys[-1] - r / 2, ys[0] + r / 2), res_m


def shift_km(a, b, res_m, fade_km=3, smooth_km=1.2):
    """How far mosaic b must move (km east, km north) to line up with mosaic a on the same grid, by phase
    correlation of their features (high-passed, each faded out over `fade_km` from its own edges so the frame
    outlines do not decide the match), and the match strength (peak over mean: above ~20 is a clear match).
    Use a large window (~100 km) so the two strips overlap even when placed far apart."""
    import numpy as np
    from scipy.ndimage import distance_transform_edt, gaussian_filter

    def prep(x):
        ok = np.isfinite(x)
        y = np.where(ok, x, 0)
        y = y - gaussian_filter(y, smooth_km * 1000 / res_m)
        return y * np.clip(distance_transform_edt(ok) * res_m / (fade_km * 1000), 0, 1)
    R = np.fft.fft2(prep(a)) * np.conj(np.fft.fft2(prep(b)))
    c = np.abs(np.fft.ifft2(R / (np.abs(R) + 1e-9)))
    dy, dx = np.unravel_index(np.argmax(c), c.shape)
    dy = dy - c.shape[0] if dy > c.shape[0] // 2 else dy
    dx = dx - c.shape[1] if dx > c.shape[1] // 2 else dx
    return dx * res_m / 1000, -dy * res_m / 1000, float(c.max() / c.mean())
