# Exchange-wide volume for the Illiquid tab

Around a contract roll, traders keep using the old month for days, so firm-wide FundedNext fills lag the real market.
The Illiquid check therefore prefers **exchange-wide daily volume per contract month** (Tradovate market data) and falls back
to the firm-wide fills when the data has no row for that product and trade date.

## How it works (nothing runs on anyone's machine at check time)
- `volume_data/volume.json` is a plain file committed in this repo: `{"volume": {"MGCZ6": {"2026-11-25": 124903, ...}}, "asOf": ...}`.
- `dashboard.html` fetches it from the same place it is served from (GitHub Pages, a local server, a zip on a colleague's PC).
  Override the location with `?volume=<url>`. Opening the page as `file://` blocks the fetch: serve it over http instead
  (e.g. `python -m http.server` in this folder) or the check silently uses the fills fallback.
- The Details table says which source was used ("exchange-wide" or "firm-wide ... fallback").

## Easiest way to host it: `python serve.py`
One command serves the dashboard and keeps `volume_data/volume.json` fresh in the background (at startup, then every 6 hours;
`--hours N` to change, `--no-refresh` to only serve, `--host 0.0.0.0 --port 8080` to share on a network, default is this computer only).
If a refresh fails it logs it, keeps the previous file and keeps serving; the page then uses the fills for missing dates.
Setup on the host (Windows/Mac/Linux): Python 3.9+, `pip install playwright tzdata`, `playwright install chromium`, and a Tradovate
demo login as env vars `TRADOVATE_USER` / `TRADOVATE_PASS` or a `tradovate_credentials.json` next to `serve.py`
(copy `tradovate_credentials.example.json`; the real file is gitignored and never served). Do not commit the login.

## Refreshing by hand instead
Anyone with a free Tradovate demo login can do it, on Mac, Windows or Linux:

    pip install playwright tzdata
    playwright install chromium
    # credentials: env vars TRADOVATE_USER and TRADOVATE_PASS, or a JSON file {"username","password"} named in TRADOVATE_CRED
    python tools/update_volume.py                     # default products (see DEFAULT_PRODUCTS in the script)
    python tools/update_volume.py --products MGC GC   # only some products
    git add volume_data/volume.json && git commit -m "Refresh exchange volume" && git push

- Only completed days are stored (today is skipped, so a liquidation from today uses the fallback); older days stay in the file.
- A product missing from `DEFAULT_PRODUCTS`/`CYCLE` in `tools/update_volume.py` has no exchange volume: add it there.
- Refresh whenever you audit recent cases (roll periods especially); a stale file only means "fallback" for newer dates.
- Never commit credentials. The login code is `chart_shot/chart_shot.py` (`load_cred`).
