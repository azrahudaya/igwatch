#!/usr/bin/env python3
"""Panen daftar following/followers akun lewat dialog IG (read-only).

Cara kerja: buka profil, klik tautan "N following" (anchor role=link href="#"),
lalu dialog muncul. Daftar dibaca dari anchor di dalam dialog, ditambah filter
kata kunci lewat kotak pencarian di dialog supaya tidak perlu scroll 2.500 akun.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import igw

KEYWORDS = ["lomba", "info", "loker", "magang", "beasiswa", "kampus", "hima",
            "event", "kompetisi", "paper", "jurnal", "tech", "coding", "bootcamp",
            "karir", "seminar"]

SCROLL_DLG = """() => {
  const d = document.querySelector('[role="dialog"]');
  if (!d) return 0;
  const sc = [...d.querySelectorAll('div')].filter(e => e.scrollHeight > e.clientHeight + 40);
  for (const e of sc) e.scrollTop = e.scrollHeight;
  return sc.length;
}"""

ROWS = """() => {
  const d = document.querySelector('[role="dialog"]');
  if (!d) return [];
  return [...d.querySelectorAll('a[href^="/"]')].map(a => {
    const href = a.getAttribute('href') || '';
    const m = href.match(/^\\/([A-Za-z0-9._]{2,30})\\/?$/);
    return m ? {username: m[1], text: (a.innerText || '').replace(/\\s+/g, ' ').trim()} : null;
  }).filter(Boolean);
}"""


def harvest(username, kind="following", batches=10, keywords=KEYWORDS):
    out = {}
    with igw.Session("desktop", quiet=True) as s:
        if not s.logged_in():
            raise SystemExit("belum login")
        p = s.page
        p.goto(f"https://www.instagram.com/{username}/", wait_until="domcontentloaded")
        p.wait_for_timeout(5500)
        link = p.locator('a[role="link"][href="#"]').filter(
            has_text=re.compile(kind, re.I)).first
        link.click()
        p.wait_for_timeout(4000)
        if not p.evaluate("() => document.querySelectorAll('[role=\"dialog\"]').length"):
            raise SystemExit("dialog tidak terbuka")

        def collect(tag):
            for r in p.evaluate(ROWS):
                if r["username"] not in out:
                    out[r["username"]] = {"username": r["username"],
                                          "text": r["text"], "via": tag}

        collect("awal")
        idle = 0
        for i in range(batches):
            n = p.evaluate(SCROLL_DLG)
            p.wait_for_timeout(1700)
            before = len(out)
            collect("scroll")
            if len(out) == before:
                idle += 1
                if idle >= 3:
                    break
            else:
                idle = 0
        print(f"  tanpa filter: {len(out)} akun")

        box = p.locator('[role="dialog"] input').first
        for kw in keywords:
            try:
                box.fill("")
                box.fill(kw)
                p.wait_for_timeout(2300)
                before = len(out)
                collect(kw)
                for _ in range(2):
                    p.evaluate(SCROLL_DLG)
                    p.wait_for_timeout(1400)
                    collect(kw)
                print(f"  '{kw}': +{len(out) - before} (total {len(out)})")
            except Exception as e:
                print(f"  '{kw}': gagal {e}")
        return list(out.values())


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else "azrahudaya"
    kind = sys.argv[2] if len(sys.argv) > 2 else "following"
    rows = harvest(target, kind)
    out = Path(__file__).parent / "data" / f"{target}-{kind}.json"
    out.write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    print(f"{len(rows)} akun -> {out}")
    for r in rows[:40]:
        print("  ", r["username"], "|", r["text"][:50], "| via", r["via"])


if __name__ == "__main__":
    main()
