# Historical imagery (before 1985)

Tree cover reference from declassified spy-satellite photographs (CORONA and its successors, 1960–1984),
at review sites where we already have recent very-high-resolution images. Stereo frames may be turned into
surface models (DSMs) that show the pattern of sparse trees in the taiga–tundra ecotone 50–60 years ago.

The declassified images are public domain (USGS EROS), so chips and results made from them can be committed.

| Path | What |
|---|---|
| `declass_search.ipynb` | Searches the USGS archive in a 10–20 km north-south box around each point of interest; groups frames into fore and aft strips; maps footprints; views each strip as a mosaic of USGS browse images |
| `declass.py` | USGS EarthExplorer machine-to-machine (M2M) search, used by the notebook |
| `data/` | Search results: frame footprints and metadata (GeoJSON), strips and per-point summary (CSV) |
| `chips/<set>/` | Chips cut from orthorectified historical frames (to come) |
| `dsm/` | DSMs and layers from them (to come; GeoTIFFs are not committed) |

## Collections

| EarthExplorer | Years | Cameras | Stereo |
|---|---|---|---|
| Declass 1 (`corona2`) | 1960–1972 | CORONA KH-4/4A/4B panoramic, ARGON, LANYARD | fore + aft cameras on one pass |
| Declass 2 (`declassii`) | 1963–1980 | KH-7 surveillance, KH-9 mapping camera | KH-9 mapping: overlapping frames |
| Declass 3 (`declassiii`) | 1971–1984 | KH-9 HEXAGON panoramic | fore + aft cameras on one pass |

## USGS login for the search

The search uses the M2M API, which needs a USGS ERS account with M2M access and an application token:

1. Sign in at https://ers.cr.usgs.gov and request M2M access under your profile's Access Request
   (USGS approves it; this can take a few days).
2. Once approved, create an application token under your profile's Application Tokens.
3. Add it to the credentials file (`~/my-private-bucket/credentials.ini` on the MAAP Hub):

```
[USGS_M2M]
username = <your ERS username>
token = <application token>
```

The token is never printed. Frames that USGS has not yet scanned must be ordered for scanning in EarthExplorer
before they can be downloaded.
