"""Refresh volume_data/volume.json: exchange-wide DAILY volume per contract month, from Tradovate market data.

The Illiquid tab reads that file (committed in this repo) to decide which month is the active one around a contract
roll. The dashboard itself never talks to Tradovate and nothing here needs to keep running: run this script now and
then, commit the updated JSON, push. Whoever has a (free) Tradovate demo login can run it, on Mac, Windows or Linux.

Setup (once):
    pip install playwright tzdata && playwright install chromium
Credentials (either one):
    - env vars TRADOVATE_USER and TRADOVATE_PASS, or
    - a JSON file {"username": "...", "password": "..."} whose path is in TRADOVATE_CRED
      (default: ~/.tradovate/test_account.json). Never commit it.
Run:
    python tools/update_volume.py                      # default products, newest ~120 trading days
    python tools/update_volume.py --products MGC GC    # only these products
    python tools/update_volume.py --symbols MGCZ6 MGCG7
Only completed days are stored (today's partial bar is skipped); older days already in the file are kept.
"""
import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "chart_shot"))
from playwright.sync_api import sync_playwright  # noqa: E402
import chart_shot as cs  # noqa: E402

OUT = os.path.join(ROOT, "volume_data", "volume.json")
MD_URL = "wss://md.tradovateapi.com/v1/websocket"
CT = ZoneInfo("America/Chicago")

# Listed month codes per product. Anything not listed (or that has no bars) is skipped quietly.
ALL = "FGHJKMNQUVXZ"
CYCLE = {
    "MGC": "GJMQVZ", "GC": "GJMQVZ", "SIL": "HKNUZ", "SI": "HKNUZ", "HG": "HKNUZ", "MHG": "HKNUZ",
    "MNQ": "HMUZ", "NQ": "HMUZ", "MES": "HMUZ", "ES": "HMUZ", "MYM": "HMUZ", "YM": "HMUZ", "M2K": "HMUZ", "RTY": "HMUZ",
    "MCL": ALL, "CL": ALL, "NG": ALL, "MNG": ALL,
}
DEFAULT_PRODUCTS = ["MGC", "GC", "SIL", "SI", "MNQ", "NQ", "MES", "ES", "MYM", "YM", "M2K", "RTY", "MCL", "CL"]

WS_JS = """async ([tok, syms, counts, url]) => new Promise(res => {
  const ws = new WebSocket(url); const out = {data: {}, rateLimited: false}; let k = -1, id = 1, cur = null, timer = null, hb = null;
  const finish = () => { clearTimeout(timer); clearInterval(hb); try { ws.close(); } catch (e) {} res(out); };
  const arm = () => { clearTimeout(timer); timer = setTimeout(() => { out.data[cur].error = 'timeout'; next(); }, 6000); };
  const next = () => {
    clearTimeout(timer); k++;
    if (k >= syms.length) return finish();
    cur = syms[k]; out.data[cur] = {bars: []}; id++;
    ws.send('md/getChart\\n' + id + '\\n\\n' + JSON.stringify({symbol: cur,
      chartDescription: {underlyingType: 'DailyBar', elementSize: 1, elementSizeUnit: 'UnderlyingUnits', withHistogram: false},
      timeRange: {asMuchAsElements: counts[k]}}));
    arm();
  };
  setTimeout(finish, 12000 * syms.length + 30000);
  ws.onmessage = ev => { const d = String(ev.data);
    if (d === 'o') { ws.send('authorize\\n0\\n\\n' + tok); return; }
    if (!d.startsWith('a[')) return;
    let msgs; try { msgs = JSON.parse(d.slice(1)); } catch (e) { return; }
    for (const m of msgs) {
      if (m.d && m.d['p-message'] && /rate limit/i.test(m.d['p-message'])) { out.rateLimited = true; return finish(); }
      if (m.i === 0 && m.s === 200) { hb = setInterval(() => { try { ws.send('[]'); } catch (e) {} }, 2500); next(); }
      else if (m.i === 0) { out.error = 'authorize failed'; return finish(); }
      else if (m.i === id && m.s && m.s !== 200) { out.data[cur].error = 'status ' + m.s; next(); }
      else if (m.e === 'chart' && m.d && m.d.charts) for (const c of m.d.charts) {
        if (c.bars) out.data[cur].bars.push(...c.bars);
        if (c.eoh) next(); else arm();
      }
    } };
  ws.onerror = () => { out.error = 'ws error'; finish(); }; });"""


def candidate_symbols(products):
    """Contract months from ~3 months ago to ~10 months ahead, in each product's listing cycle."""
    today = date.today()
    out = []
    for p in products:
        for k in range(-3, 11):
            m = (today.month - 1 + k) % 12
            y = today.year + (today.month - 1 + k) // 12
            code = ALL[m]
            if code in CYCLE.get(p, ALL):
                out.append(f"{p}{code}{y % 10}")
    return out


def write_json(data):
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    lines = [f'  {json.dumps(s)}: {json.dumps(dict(sorted(d.items())))}' for s, d in sorted(data["volume"].items())]
    empty = json.dumps(dict(sorted(data.get("empty", {}).items())))
    head = f'{{\n "source": "tradovate-daily-bars",\n "asOf": {json.dumps(data["asOf"])},\n "empty": {empty},\n "volume": {{\n'
    tmp = OUT + ".tmp"      # write then swap, so a page loading the file never sees a half-written one
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(head + ",\n".join(lines) + "\n }\n}\n")
    os.replace(tmp, OUT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--products", nargs="*", default=DEFAULT_PRODUCTS)
    ap.add_argument("--symbols", nargs="*", help="exact symbols instead of --products")
    ap.add_argument("--days", type=int, default=120, help="daily bars to request per contract")
    ap.add_argument("--all", action="store_true", help="also re-fetch contracts that already ended")
    a = ap.parse_args()
    syms = a.symbols or candidate_symbols(a.products)

    data = {"volume": {}}
    if os.path.exists(OUT):
        data = json.load(open(OUT, encoding="utf-8"))
    today_ct = datetime.now(CT).date().isoformat()

    # Tradovate allows 180 market-data requests per hour, so ask only for what is needed: skip contracts that already ended
    # (last stored day more than 10 days ago), and for the rest request just the days since the last stored one.
    todo, counts = [], []
    for sym in syms:
        if not a.all and data.get("empty", {}).get(sym, "") > (date.fromisoformat(today_ct) - timedelta(days=7)).isoformat():
            continue                                            # checked in the last 7 days and had no data
        have = data["volume"].get(sym)
        last = max(have) if have else None
        gap = (date.fromisoformat(today_ct) - date.fromisoformat(last)).days if last else None
        if gap is not None and gap > 10 and not a.all:
            continue
        todo.append(sym)
        counts.append(a.days if gap is None else min(a.days, gap + 5))
    print(f"{len(todo)} contracts to fetch ({len(syms) - len(todo)} already ended).")
    if not todo:
        return

    tokens = {}
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_context(timezone_id="America/Chicago").new_page()

        def on_resp(r):
            if "auth/accesstokenrequest" in r.url:
                try:
                    j = r.json()
                    if j.get("mdAccessToken"):
                        tokens["md"] = j["mdAccessToken"]
                except Exception:
                    pass
        pg.on("response", on_resp)
        cs.login(pg)
        if "md" not in tokens:
            sys.exit("Logged in but no market-data token was captured; Tradovate may have changed its login page.")
        res = pg.evaluate(WS_JS, [tokens["md"], todo, counts, MD_URL])
        b.close()
    if res.get("error"):
        print("Market-data connection:", res["error"])
    got = 0
    for sym in todo:
        r = res["data"].get(sym)
        if r is None:
            continue                                            # not reached (rate limit stopped the run)
        days = {}
        for x in r["bars"]:
            d = str(x.get("timestamp", ""))[:10]                # bar timestamp is YYYY-MM-DDT00:00Z = the trade date
            v = (x.get("upVolume") or 0) + (x.get("downVolume") or 0)
            if d and d < today_ct and v > 0:
                days[d] = v
        if days:
            data["volume"].setdefault(sym, {}).update(days)
            data.get("empty", {}).pop(sym, None)
            got += 1
            print(f"{sym}: {len(days)} days, latest {max(days)}")
        elif not res.get("rateLimited"):
            data.setdefault("empty", {})[sym] = today_ct
            print(f"{sym}: no data{' (' + r['error'] + ')' if r.get('error') else ''}")
    if res.get("rateLimited"):
        print("Tradovate market-data rate limit hit (180 requests per hour). Run again later; contracts not reached are kept as they were.")
    if not got:
        sys.exit(3 if res.get("rateLimited") else "No volume came back; leaving volume.json untouched.")
    data["asOf"] = datetime.now(CT).strftime("%Y-%m-%dT%H:%M:%S%z")
    write_json(data)
    print(f"Wrote {OUT}: {len(data['volume'])} contracts, as of {data['asOf']}")


if __name__ == "__main__":
    main()
