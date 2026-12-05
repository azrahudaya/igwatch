#!/usr/bin/env python3
"""igw - Instagram watcher read-only (lomba / call for paper / loker).

Cara kerja: Chrome sungguhan + profil khusus yang login manual oleh user.
Data diambil dari respons GraphQL yang IG muat sendiri saat halaman dibuka
(dipasang hook di window.fetch), plus harvest DOM sebagai cadangan.
Tidak pernah mengetik kredensial, tidak pernah like/comment/DM/follow.
"""

import argparse
import glob
import json
import os
import random
import re
import socket
import subprocess
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright

HOME = Path.home()
IGW = Path(__file__).resolve().parent
DATA = Path(os.environ.get("IGW_DATA", IGW / "data"))
LOGS = IGW / "logs"
LIMITS = DATA / "limits.json"
POSTS = DATA / "posts.jsonl"
PROFILE = Path(os.environ.get("IGW_PROFILE", HOME / ".config" / "ig-chrome"))
PORT = 9223
CDP = f"http://127.0.0.1:{PORT}"
WIB = timezone(timedelta(hours=7))

DELAY_MIN, DELAY_MAX = 5.0, 10.0
MAX_PAGES_PER_RUN = 55
MAX_PAGES_PER_DAY = 180

HOOK_JS = """() => {
  if (window.__igw) return 'sudah';
  window.__igw = [];
  const OF = window.fetch;
  window.fetch = async (...a) => {
    const r = await OF(...a);
    try {
      const u = (typeof a[0] === 'string') ? a[0] : ((a[0] && a[0].url) || '');
      if (/graphql|\\/api\\/v1\\//.test(u)) {
        const c = r.clone();
        c.text().then(t => {
          if (t && t.length < 3000000 && t.indexOf('"code"') > -1) {
            window.__igw.push(t);
            if (window.__igw.length > 40) window.__igw.shift();
          }
        }).catch(() => {});
      }
    } catch (e) {}
    return r;
  };
  return 'dipasang';
}"""

DOM_JS = """() => {
  const links = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href*="/p/"], a[href*="/reel/"]')) {
    const href = a.href.split('?')[0];
    if (seen.has(href)) continue;
    seen.add(href);
    const img = a.querySelector('img');
    links.push({href: href, alt: img ? (img.getAttribute('alt') || '') : '',
                src: img ? (img.getAttribute('src') || '') : '',
                text: (a.innerText || '').slice(0, 300)});
  }
  const users = [...document.querySelectorAll('a[href^="/"]')]
    .map(a => (a.getAttribute('href') || '').replace(/\\//g, ''))
    .filter(x => x && !/^(explore|reels|direct|accounts|p|reel|stories|about|legal|api|web|emails|session|challenge)$/.test(x))
    .filter((x, i, arr) => arr.indexOf(x) === i);
  const tags = [...document.querySelectorAll('a[href*="/explore/tags/"]')]
    .map(a => (a.getAttribute('href') || '').split('/explore/tags/')[1].replace(/\\//g, ''))
    .filter((x, i, arr) => x && arr.indexOf(x) === i);
  return {links: links, users: users, tags: tags,
          text: document.body.innerText.slice(0, 2000)};
}"""


def now():
    return datetime.now(WIB)


def say(msg=""):
    print(msg, flush=True)


# ---------------------------------------------------------------- chrome
def port_open(port=PORT):
    s = socket.socket()
    s.settimeout(0.4)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def launch_chrome(mode="offscreen"):
    PROFILE.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    if mode == "offscreen":
        display = os.environ.get("IGW_DISPLAY", ":98")
        if not Path(f"/tmp/.X11-unix/X{display.lstrip(':')}").exists():
            subprocess.Popen(["Xvfb", display, "-screen", "0", "1440x900x24",
                              "-nolisten", "tcp"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.5)
    else:
        display = os.environ.get("IGW_DISPLAY", ":0")
    env = dict(os.environ, DISPLAY=display)
    if display == ":0" and not os.environ.get("XAUTHORITY"):
        auth = glob.glob(f"/run/user/{os.getuid()}/.mutter-Xwaylandauth.*")
        if auth:
            env["XAUTHORITY"] = auth[0]
    args = ["google-chrome", f"--user-data-dir={PROFILE}",
            f"--remote-debugging-port={PORT}", "--remote-allow-origins=*",
            "--no-first-run", "--no-default-browser-check",
            "--window-size=1440,900", "https://www.instagram.com/"]
    log = open(LOGS / "chrome.log", "a")
    subprocess.Popen(args, env=env, stdout=log, stderr=log, start_new_session=True)
    for _ in range(40):
        if port_open():
            return True
        time.sleep(0.5)
    return False


def ensure_chrome(mode="offscreen"):
    return True if port_open() else launch_chrome(mode)


# ---------------------------------------------------------------- kuota
def _today():
    return now().strftime("%Y-%m-%d")


def load_limits():
    d = {}
    if LIMITS.exists():
        try:
            d = json.loads(LIMITS.read_text())
        except Exception:
            d = {}
    if d.get("tanggal") != _today():
        d = {"tanggal": _today(), "pages": 0, "pause_until": d.get("pause_until")}
    d.setdefault("pages", d.pop("calls", 0))
    return d


def save_limits(d):
    DATA.mkdir(parents=True, exist_ok=True)
    LIMITS.write_text(json.dumps(d, indent=1))


def pause(hours=6, reason="rate_limit"):
    d = load_limits()
    d["pause_until"] = (now() + timedelta(hours=hours)).isoformat()
    d["pause_reason"] = reason
    save_limits(d)


def paused():
    p = load_limits().get("pause_until")
    if not p:
        return None
    try:
        until = datetime.fromisoformat(p)
    except Exception:
        return None
    return until if until > now() else None


# ---------------------------------------------------------------- sesi
class Session:
    def __init__(self, mode="offscreen", quiet=False):
        self.mode = mode
        self.quiet = quiet
        self.pages = 0
        self._pw = None
        self.page = None
        self.user_id = ""

    def __enter__(self):
        if paused():
            raise SystemExit(f"Jeda aktif sampai {paused().strftime('%Y-%m-%d %H:%M')} WIB "
                             f"(pakai `igw pause --lift` kalau mau paksa)")
        if not ensure_chrome(self.mode):
            raise SystemExit("Chrome gagal hidup / port 9223 tidak terbuka")
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.connect_over_cdp(CDP)
        ctx = self.browser.contexts[0]
        pages = [p for p in ctx.pages if "instagram.com" in p.url]
        self.page = pages[0] if pages else (ctx.pages[0] if ctx.pages else ctx.new_page())
        self.page.set_default_timeout(60000)
        ck = {c["name"]: c["value"] for c in ctx.cookies("https://www.instagram.com")}
        self.user_id = ck.get("ds_user_id", "")
        return self

    def __exit__(self, *a):
        try:
            self._pw.stop()
        except Exception:
            pass

    def logged_in(self):
        return bool(self.user_id)

    def wait(self):
        t = random.uniform(DELAY_MIN, DELAY_MAX)
        if not self.quiet:
            say(f"      .. jeda {t:.1f}s")
        time.sleep(t)

    def _budget(self):
        if self.pages >= MAX_PAGES_PER_RUN:
            raise SystemExit(f"Batas {MAX_PAGES_PER_RUN} halaman per run tercapai, berhenti (aman).")
        d = load_limits()
        if d.get("pages", 0) >= MAX_PAGES_PER_DAY:
            raise SystemExit(f"Kuota harian {MAX_PAGES_PER_DAY} halaman habis, berhenti (aman).")

    def _tick(self):
        self.pages += 1
        d = load_limits()
        d["pages"] = d.get("pages", 0) + 1
        save_limits(d)

    def navigate(self, url, scrolls=5):
        """Buka halaman IG, scroll seperti manusia, rekam payload GraphQL."""
        self._budget()
        blobs = []

        def on_resp(r):
            u = r.url
            if "/graphql" in u or "/api/v1/" in u:
                try:
                    t = r.text()
                except Exception:
                    return
                if t and '"code"' in t and len(t) < 3000000:
                    blobs.append(t)

        self.page.on("response", on_resp)
        try:
            self.page.goto(url, wait_until="domcontentloaded")
            self.page.wait_for_timeout(random.randint(3000, 4500))
            self._tick()
            for _ in range(scrolls):
                self.page.mouse.wheel(0, random.randint(1500, 2400))
                self.page.wait_for_timeout(random.randint(1600, 3000))
            dom = self.page.evaluate(DOM_JS)
        finally:
            try:
                self.page.remove_listener("response", on_resp)
            except Exception:
                pass
        return blobs, dom

    def on_wall(self):
        return "accounts/login" in self.page.url or "accounts/onetap" in self.page.url


# ---------------------------------------------------------------- parse
def walk(node, out):
    if isinstance(node, dict):
        if isinstance(node.get("code"), str) and (
                "taken_at" in node or "taken_at_timestamp" in node
                or "image_versions2" in node or "edge_media_to_caption" in node):
            out.append(node)
            return
        for v in node.values():
            walk(v, out)
    elif isinstance(node, list):
        for v in node:
            walk(v, out)


def caption_of(n):
    c = n.get("caption")
    if isinstance(c, dict) and c.get("text"):
        return c["text"]
    try:
        return n["edge_media_to_caption"]["edges"][0]["node"]["text"]
    except Exception:
        return n.get("accessibility_caption") or ""


def user_of(n):
    u = n.get("user") or n.get("owner") or {}
    return u.get("username", "") if isinstance(u, dict) else ""


def ts_of(n):
    for k in ("taken_at", "taken_at_timestamp"):
        if n.get(k):
            return int(n[k])
    return None


def media_from_blobs(blobs, source, query, username=""):
    out, seen = [], set()
    for b in blobs:
        try:
            data = json.loads(b)
        except Exception:
            continue
        nodes = []
        walk(data, nodes)
        for n in nodes:
            code = n.get("code")
            if not code or code in seen:
                continue
            seen.add(code)
            ts = ts_of(n)
            img = n.get("display_url") or ""
            if not img:
                try:
                    img = n["image_versions2"]["candidates"][0]["url"]
                except Exception:
                    img = ""
            out.append({
                "source": source,
                "query": query,
                "img": img,
                "shortcode": code,
                "url": f"https://www.instagram.com/p/{code}/",
                "username": user_of(n) or username,
                "taken_at": ts,
                "tanggal": datetime.fromtimestamp(ts, WIB).strftime("%Y-%m-%d") if ts else "",
                "caption": (caption_of(n) or "").strip(),
            })
    return out


def media_from_dom(dom, source, query, username=""):
    out = []
    for l in dom.get("links", []):
        m = re.search(r"/(?:p|reel)/([^/]+)/?$", l["href"])
        if not m:
            continue
        cap = (l.get("alt") or l.get("text") or "").strip()
        ts, tgl = None, ""
        d = re.search(r"on (\w{3,9} \d{1,2}, \d{4})", cap)
        if d:
            try:
                dt = datetime.strptime(d.group(1), "%B %d, %Y").replace(tzinfo=WIB)
                ts, tgl = int(dt.timestamp()), dt.strftime("%Y-%m-%d")
            except Exception:
                pass
        out.append({
            "source": source, "query": query, "shortcode": m.group(1),
            "img": l.get("src", ""),
            "url": l["href"], "username": username, "taken_at": ts,
            "tanggal": tgl, "caption": cap,
        })
    return out


def merge(api_rows, dom_rows):
    got = {}
    for r in api_rows:
        got[r["shortcode"]] = r
    for r in dom_rows:
        if r["shortcode"] in got:
            if not got[r["shortcode"]]["caption"] and r["caption"]:
                got[r["shortcode"]]["caption"] = r["caption"]
        else:
            got[r["shortcode"]] = r
    return list(got.values())


def save_posts(rows):
    DATA.mkdir(parents=True, exist_ok=True)
    have = set()
    if POSTS.exists():
        for line in POSTS.read_text(errors="ignore").split("\n"):
            try:
                have.add(json.loads(line)["shortcode"])
            except Exception:
                pass
    new = 0
    with POSTS.open("a") as f:
        for r in rows:
            if not r.get("shortcode") or r["shortcode"] in have:
                continue
            have.add(r["shortcode"])
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            new += 1
    return new


# ---------------------------------------------------------------- collectors
def collect_user(s, username, limit=30, scrolls=4):
    blobs, dom = s.navigate(f"https://www.instagram.com/{username.lstrip('@')}/", scrolls)
    if s.on_wall():
        return [], "sesi login hilang / kena tembok login"
    rows = merge(media_from_blobs(blobs, "user", "@" + username, username),
                 media_from_dom(dom, "user", "@" + username, username))
    if not rows:
        return [], "tidak ada post terbaca (privat / kosong / selector berubah)"
    rows.sort(key=lambda r: r.get("taken_at") or 0, reverse=True)
    return rows[:limit], None


def collect_tag(s, tag, limit=60, scrolls=6):
    blobs, dom = s.navigate(f"https://www.instagram.com/explore/tags/{tag.lstrip('#')}/", scrolls)
    if s.on_wall():
        return [], "sesi login hilang / kena tembok login"
    rows = merge(media_from_blobs(blobs, "tag", "#" + tag),
                 media_from_dom(dom, "tag", "#" + tag))
    if not rows:
        return [], "tidak ada post terbaca (tag kosong / selector berubah)"
    rows.sort(key=lambda r: r.get("taken_at") or 0, reverse=True)
    return rows[:limit], None


def search_entities(s, term):
    """Halaman keyword IG tidak lagi menghasilkan daftar akun yang bisa dipakai.

    Terbukti: hasilnya cuma shortcode post + username sendiri. Benih target
    disusun dari mesin pencari (`site:instagram.com ...`), bukan dari sini.
    """
    raise SystemExit(
        "`search` tidak dipakai: halaman keyword IG tidak memberi daftar akun yang valid. "
        "Susun benih dengan web_search(\"site:instagram.com <topik>\"), lalu tulis ke targets.txt.")


# ---------------------------------------------------------------- laporan
KAT = {
    "lomba": r"\blomba\b|kompetisi|competition|contest|sayembara|hackathon|olimpiade|"
             r"pameran|festival|beasiswa|scholarship|grant\b|open registration|"
             r"rekrutmen peserta|pendaftaran (peserta|tim)",
    "cfp": r"call for paper|call for papers|\bcfp\b|conference|konferensi|"
           r"proceeding|prosiding|journal|jurnal|scopus|sinta|abstract submission|"
           r"submit (your )?(paper|abstract|manuscript)|paper submission",
    "loker": r"\bloker\b|lowongan|hiring|we are hiring|dibutuhkan|rekrutmen|recruitment|"
             r"internship|magang|karir|career|apply now|open position|full.?time|"
             r"part.?time|freelance|remote\b|walk.?in interview",
}
BULAN = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "mei": 5, "may": 5, "jun": 6,
         "jul": 7, "agu": 8, "aug": 8, "sep": 9, "okt": 10, "oct": 10, "nov": 11,
         "des": 12, "dec": 12}
TGL_RE = re.compile(
    r"\b(\d{1,2})\s*(jan\w*|feb\w*|mar\w*|apr\w*|mei|may|jun\w*|jul\w*|agu\w*|aug\w*|"
    r"sep\w*|okt\w*|oct\w*|nov\w*|des\w*|dec\w*)\s*(\d{4})?", re.I)
NUM_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")


def dates_in(text, ref=None):
    """Semua tanggal di caption, dikembalikan sebagai datetime (tahun ditebak kalau kosong)."""
    ref = ref or now()
    out = []
    for d, mon, y in TGL_RE.findall(text or ""):
        try:
            m = BULAN[mon[:3].lower()]
            year = int(y) if y else ref.year
            dt = datetime(year, m, int(d), tzinfo=WIB)
            if not y and dt < ref - timedelta(days=120):
                dt = dt.replace(year=year + 1)
            out.append(dt)
        except Exception:
            continue
    for d, m, y in NUM_RE.findall(text or ""):
        try:
            out.append(datetime(int(y), int(m), int(d), tzinfo=WIB))
        except Exception:
            continue
    return out


def classify(text):
    t = " " + re.sub(r"\s+", " ", (text or "").lower()) + " "
    return [k for k, rx in KAT.items() if re.search(rx, t)]


def deadline_of(text, ref=None):
    """Tenggat terdekat yang belum lewat; kalau semua lewat, tandai lewat."""
    ref = ref or now()
    ds = sorted(dates_in(text, ref))
    if not ds:
        return "", None
    depan = [d for d in ds if d >= ref - timedelta(days=1)]
    if depan:
        return depan[0].strftime("%d %b %Y"), depan[0]
    return "lewat " + ds[-1].strftime("%d %b %Y"), ds[-1]


def digest(days=45, out=None):
    if not POSTS.exists():
        raise SystemExit("belum ada data, jalankan collect dulu")
    rows = []
    for l in POSTS.read_text(errors="ignore").split("\n"):
        if not l.strip():
            continue
        try:
            rows.append(json.loads(l))
        except Exception:
            continue
    uniq = {}
    for r in rows:
        if r["shortcode"] not in uniq or (not uniq[r["shortcode"]]["caption"] and r["caption"]):
            uniq[r["shortcode"]] = r
    cutoff = int((now() - timedelta(days=days)).timestamp())
    items, tua, sekolah = [], 0, 0
    SEKOLAH = re.compile(r"\b(SD|SMP|SMA|SMK|MTs|siswa|pelajar)\b")
    KAMPUS = re.compile(r"mahasiswa|universitas|kampus|politeknik|kuliah|sarjana|\bS1\b|\bD4\b", re.I)
    for r in uniq.values():
        cap = r["caption"] or ""
        kat = classify(cap)
        if not kat:
            continue
        if r.get("taken_at") and r["taken_at"] < cutoff:
            tua += 1
            continue
        if SEKOLAH.search(cap) and not KAMPUS.search(cap):
            sekolah += 1
            continue
        dl, dl_dt = deadline_of(cap)
        items.append({**r, "kategori": kat, "deadline": dl, "dl_dt": dl_dt})
    habis = now()
    # buang duplikat: teks awal sama, di hari yang sama
    seen_txt, dedup = set(), []
    for i in items:
        key = re.sub(r"\W+", "", (i["caption"] or "")[:200].lower())
        if key in seen_txt:
            continue
        seen_txt.add(key)
        dedup.append(i)
    items = dedup
    items.sort(key=lambda x: (x.get("taken_at") or 0), reverse=True)
    items.sort(key=lambda x: (x["dl_dt"] is not None and x["dl_dt"] >= habis - timedelta(days=1)),
               reverse=True)
    lines = [f"# IG radar, {now().strftime('%d %B %Y')}", "",
             f"{len(uniq)} unique posts collected, {len(items)} relevant in the last {days} days.",
             f"({tua} older relevant posts and {sekolah} school-only posts skipped.)", ""]
    for kat, title in (("lomba", "COMPETITIONS"), ("cfp", "CALL FOR PAPERS"), ("loker", "JOBS")):
        sub = [i for i in items if kat in i["kategori"]]
        if not sub:
            continue
        lines += [f"## {title} ({len(sub)})", ""]
        if len(sub) > 40:
            lines.append(f"(showing the top 40 of {len(sub)}, the rest is in data/posts.jsonl)")
            lines.append("")
        for i in sub[:40]:
            cap = re.sub(r"\s+", " ", i["caption"]).strip()
            head = cap[:200] + ("..." if len(cap) > 200 else "")
            lines.append(f"- {head}")
            meta = [i["url"]]
            if i["tanggal"]:
                meta.append(i["tanggal"])
            if i["username"]:
                meta.append("@" + i["username"])
            elif i["query"]:
                meta.append(i["query"])
            if i["deadline"]:
                meta.append("deadline: " + i["deadline"])
            lines.append("  " + " | ".join(meta))
            lines.append("")
    txt = "\n".join(lines)
    if out:
        Path(out).write_text(txt)
        say(f"laporan: {out}")
    say(txt)
    return txt


# ---------------------------------------------------------------- commands
def cmd_doctor(a):
    say(f"chrome CDP 127.0.0.1:{PORT}: {'hidup' if port_open() else 'mati'}")
    say(f"profil        : {PROFILE}")
    d = load_limits()
    say(f"kuota hari ini: {d.get('pages', 0)}/{MAX_PAGES_PER_DAY} halaman")
    p = paused()
    if p:
        say(f"JEDA AKTIF    : sampai {p.strftime('%Y-%m-%d %H:%M')} WIB")
    if not port_open():
        say("status        : jalankan `igw login` dulu")
        return
    with Session(a.mode, quiet=True) as s:
        if not s.logged_in():
            say("status        : BELUM LOGIN")
            return
        s.page.goto("https://www.instagram.com/", wait_until="domcontentloaded")
        s.page.wait_for_timeout(4000)
        walled = s.on_wall()
        say(f"status        : {'login OK (id ' + s.user_id + ')' if not walled else 'tembok login'}")
        if not walled:
            hidden = s.page.evaluate(
                """() => {
                  const t = document.body.innerText;
                  const m = t.match(/^([a-z0-9._]{2,30})\\n/);
                  return m ? m[1] : '';
                }""")
            say(f"nama di UI    : {hidden}" if hidden else "nama di UI    : (tidak terbaca)")


def cmd_login(a):
    if not ensure_chrome("desktop" if a.visible else "offscreen"):
        raise SystemExit("chrome gagal start")
    say("Chrome terbuka. Login manual akun IG kedua di jendela itu, jangan ditutup.")
    with Session(a.mode, quiet=True) as s:
        for _ in range(60):
            if s.logged_in():
                say(f"OK cookie sesi terdeteksi (ds_user_id {s.user_id})")
                return
            time.sleep(5)
    raise SystemExit("belum terdeteksi login.")


def cmd_user(a):
    with Session(a.mode) as s:
        if not s.logged_in():
            raise SystemExit("belum login, jalankan `igw login --visible`")
        rows, err = collect_user(s, a.target, a.limit, a.scrolls)
        if err:
            raise SystemExit(f"@{a.target.lstrip('@')}: {err}")
        n = save_posts(rows)
        say(f"@{a.target.lstrip('@')}: {len(rows)} post terbaca, {n} baru disimpan")
        for r in rows[:5]:
            say(f"  {r['tanggal'] or '?'} {r['url']} :: {re.sub(chr(10), ' ', r['caption'])[:100]}")


def cmd_tag(a):
    with Session(a.mode) as s:
        if not s.logged_in():
            raise SystemExit("belum login")
        rows, err = collect_tag(s, a.target, a.limit, a.scrolls)
        if err:
            raise SystemExit(f"#{a.target.lstrip('#')}: {err}")
        n = save_posts(rows)
        say(f"#{a.target.lstrip('#')}: {len(rows)} post terbaca, {n} baru disimpan")
        for r in rows[:5]:
            say(f"  {r['tanggal'] or '?'} {r['url']} :: {re.sub(chr(10), ' ', r['caption'])[:100]}")


def cmd_search(a):
    with Session(a.mode) as s:
        if not s.logged_in():
            raise SystemExit("belum login")
        e = search_entities(s, a.term)
        say("akun: " + ", ".join("@" + u for u in e["users"][:20]))
        say("tag : " + ", ".join("#" + t for t in e["tags"][:20]))


def cmd_collect(a):
    targets = [l.strip() for l in Path(a.file).read_text().splitlines()
               if l.strip() and not l.strip().startswith("#")]
    with Session(a.mode) as s:
        if not s.logged_in():
            raise SystemExit("belum login")
        total = 0
        for t in targets:
            kind, _, val = t.partition(":")
            val = val.strip()
            try:
                if kind == "user":
                    rows, err = collect_user(s, val, a.limit, a.scrolls)
                elif kind == "tag":
                    rows, err = collect_tag(s, val, a.limit, a.scrolls)
                else:
                    say(f"lewati {t} (format user: / tag:)")
                    continue
            except SystemExit as e:
                say(str(e))
                break
            if err:
                say(f"{t}: {err}")
                s.wait()
                continue
            n = save_posts(rows)
            total += n
            say(f"{t}: {len(rows)} post, {n} baru")
            s.wait()
        say(f"selesai, {total} post baru")


def cmd_digest(a):
    digest(a.days, a.out)


def cmd_pause(a):
    d = load_limits()
    if a.lift:
        d["pause_until"] = None
        d.pop("pause_reason", None)
        save_limits(d)
        say("jeda dicabut")
    else:
        pause(a.hours, a.reason)
        say(f"jeda {a.hours} jam dipasang")


def main():
    p = argparse.ArgumentParser(prog="igw", description="Instagram read-only watcher")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("doctor", help="cek kesiapan sesi")
    sp.set_defaults(fn=cmd_doctor)
    sp.add_argument("--visible", action="store_true")

    sp = sub.add_parser("login", help="buka Chrome untuk login manual")
    sp.set_defaults(fn=cmd_login)
    sp.add_argument("--visible", action="store_true")

    sp = sub.add_parser("digest", help="buat laporan markdown")
    sp.set_defaults(fn=cmd_digest)
    sp.add_argument("--days", type=int, default=45)
    sp.add_argument("--out", default=str(DATA / "laporan.md"))

    sp = sub.add_parser("pause", help="pasang/cabut jeda")
    sp.set_defaults(fn=cmd_pause)
    sp.add_argument("--hours", type=int, default=6)
    sp.add_argument("--reason", default="manual")
    sp.add_argument("--lift", action="store_true")

    sp = sub.add_parser("user", help="tarik post satu akun")
    sp.set_defaults(fn=cmd_user)
    sp.add_argument("target")
    sp.add_argument("--limit", type=int, default=30)
    sp.add_argument("--scrolls", type=int, default=4)
    sp.add_argument("--visible", action="store_true")

    sp = sub.add_parser("tag", help="tarik post satu hashtag")
    sp.set_defaults(fn=cmd_tag)
    sp.add_argument("target")
    sp.add_argument("--limit", type=int, default=60)
    sp.add_argument("--scrolls", type=int, default=6)
    sp.add_argument("--visible", action="store_true")

    sp = sub.add_parser("search", help="cari akun/tag dari kata kunci")
    sp.set_defaults(fn=cmd_search)
    sp.add_argument("term")
    sp.add_argument("--visible", action="store_true")

    sp = sub.add_parser("collect", help="jalankan daftar target dari file")
    sp.set_defaults(fn=cmd_collect)
    sp.add_argument("file")
    sp.add_argument("--limit", type=int, default=30)
    sp.add_argument("--scrolls", type=int, default=4)
    sp.add_argument("--visible", action="store_true")

    a = p.parse_args()
    a.mode = "desktop" if getattr(a, "visible", False) else "offscreen"
    a.fn(a)


if __name__ == "__main__":
    main()
