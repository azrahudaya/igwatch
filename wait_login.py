#!/usr/bin/env python3
"""Tunggu login IG terdeteksi di Chrome CDP 9223, lalu cetak status."""
import sys, time
from playwright.sync_api import sync_playwright

DEADLINE = time.time() + 20 * 60
with sync_playwright() as pw:
    br = pw.chromium.connect_over_cdp("http://127.0.0.1:9223")
    ctx = br.contexts[0]
    while time.time() < DEADLINE:
        ck = {c["name"]: c["value"] for c in ctx.cookies("https://www.instagram.com")}
        uid = ck.get("ds_user_id")
        if uid:
            pg = [p for p in ctx.pages if "instagram.com" in p.url] or ctx.pages
            who = ""
            if pg:
                try:
                    who = pg[0].evaluate(
                        "async () => {const r = await fetch('/api/v1/users/web_profile_info/?username=' + "
                        "(document.cookie.match(/ds_user_id=(\\d+)/)||[])[1], "
                        "{headers:{'x-ig-app-id':'936619743392459'},credentials:'include'});"
                        "const j = await r.json(); return (j.data&&j.data.user&&j.data.user.username)||''}"
                    )
                except Exception:
                    pass
            print(f"LOGIN_OK {who} {uid}", flush=True)
            sys.exit(0)
        time.sleep(5)
print("LOGIN_TIMEOUT", flush=True)
sys.exit(1)
