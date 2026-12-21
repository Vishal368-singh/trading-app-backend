# RA response logos

`logo-map.json` is the backend's symbol-to-logo catalog. The API reads it when
building call responses and serves the catalog at `/static/logos/logo-map.json`
for inspection. Keep keys uppercase and grouped by RA segment. Values are
paths to SVGs in this directory; the API turns them into absolute URLs using
`PUBLIC_BASE_URL`, or the current request host when that setting is blank.

All current logo files are served locally from this API so mobile clients do
not need to load image CDNs. Extend this map and add a local SVG when new
Equity, F&O, or Commodity symbols are introduced. Mapped instrument logos take
precedence over any older URL saved on a call.
