#!/usr/bin/env python3
"""Diagnosa: status mentah beberapa endpoint IG + apakah DOM profile kebaca."""
import json, sys, time
from playwright.sync_api import sync_playwright

APP = "936619743392459"
JS = """async ([url, appid, csrf]) => {
  const h = {'x-ig-app-id': appid, 'x-requested-with': 'XMLHttpRequest'};
  if (csrf) h['x-csrftoken'] = csrf;
  const t0 = Date.now();
  const r = await fetch(url, {credentials: 'include', headers: h});
  const body = await r.text();
  return {status: r.status, ms: Date.now() - t0,
          head: body.slice(0, 220), len: body.length};
}"""

with sync_playwright() as pw:
    br = pw.chromium.connect_over_cdp("http://127.0.0.1:9223")
    ctx = br.contexts[0]
    ck = {c["name"]: c["value"] for c in ctx.cookies("https://www.instagram.com")}
    csrf = ck.get("csrftoken", "")
    uid = ck.get("ds_user_id", "")
    print("ds_user_id:", uid, "| csrf:", bool(csrf))
    pg = [p for p in ctx.pages if "instagram.com" in p.url][0]
    print("url:", pg.url, "| title:", pg.title())

    for path in [
        f"/api/v1/users/{uid}/info/",
        "/api/v1/users/web_profile_info/?username=natgeo",
        "/api/v1/web/search/topsearch/?query=lomba&context=blended",
    ]:
        r = pg.evaluate(JS, [path, APP, csrf])
        print(f"\n{path}\n  status={r['status']} len={r['len']} ms={r['ms']}")
        print("  head:", r["head"].replace("\n", " ")[:200])
        time.sleep(6)

    # uji DOM: halaman profile publik
    pg.goto("https://www.instagram.com/natgeo/", wait_until="domcontentloaded")
    pg.wait_for_timeout(4000)
    print("\nDOM profile ->", pg.url)
    info = pg.evaluate("""() => {
      const metas = [...document.querySelectorAll('meta[property="og:description"],meta[name="description"]')]
        .map(m => (m.getAttribute('content')||'').slice(0,200));
      const imgs = [...document.querySelectorAll('article img[alt]')]
        .slice(0,3).map(i => i.getAttribute('alt').slice(0,160));
      const bodyLen = document.body.innerText.length;
      return {metas, imgs, bodyLen, head: document.body.innerText.slice(0,300)};
    }""")
    print(json.dumps(info, indent=1, ensure_ascii=False)[:1200])
