#!/usr/bin/env python3
"""Radar IG malam: panen info baru, OCR poster tipis, saring minat, tulis ke
Google Sheets, kirim rangkuman ke email.

Dijalankan cron jam 01:00, lalu skrip menidurkan diri secara acak 3-140 menit
supaya jam mulai tiap malam berbeda (01:03-03:20), durasi kerja 20-40 menit,
jeda antar akun ikut diacak, dan ada 1-2 kali jeda panjang biar tidak seperti mesin.

Mode uji:  --now --dry-run   (tanpa nunggu, tanpa tulis sheet, tanpa kirim email)
"""

import argparse
import base64
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import igw

HERE = Path(__file__).parent
DATA = HERE / "data"
LOGS = HERE / "logs"
STATE = DATA / "nightly-state.json"
SHEET_CFG = DATA / "sheet.json"
TOKEN = Path(os.environ.get("RADAR_GOOGLE_TOKEN", Path.home() / ".hermes" / "google_token.json"))
SCOPES_SHEET = "https://www.googleapis.com/auth/spreadsheets"


def _load_env():
    """A cron run has no shell profile, so the project keeps its settings in .env."""
    f = HERE / ".env"
    if not f.exists():
        return
    for line in f.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()

EMAIL_TO = os.environ.get("RADAR_EMAIL", "")
TARGETS = Path(os.environ["RADAR_TARGETS"]) if os.environ.get("RADAR_TARGETS") \
    else DATA / "targets-nighty.txt"

START_WINDOW = (3, 140)      # menit setelah 01:00
DURATION = (25, 45)          # menit kerja
LONG_PAUSE = (2 * 60, 7 * 60)  # detik, 1-2 kali per malam

TECH = re.compile(
    r"informatika|teknologi|software|programmer|developer|coding|hackathon|data scien|"
    r"machine learning|artificial intel|\bAI\b|\bML\b|\bweb\b|mobile|aplikasi|cyber|"
    r"security|robot|IoT|UI/UX|design|desain|game|startup|digital|komputer|cloud|devops",
    re.I)
BEASISWA = re.compile(r"beasiswa|scholarship|awardee|grant|fully funded|tuition", re.I)
MAGANG = re.compile(r"magang|internship|intern\b|part.?time|freelance|remote", re.I)
MAGANG_IT = re.compile(
    r"(?:magang|internship|intern|lowongan|hiring|posisi)[^.]{0,90}"
    r"(?:\bIT\b|informatika|programmer|developer|software|engineer|data|web|mobile|"
    r"cloud|devops|qa\b|ui/ux)", re.I)
LOMBA = re.compile(r"lomba|kompetisi|competition|contest|sayembara|olimpiade|hackathon", re.I)
CFP = re.compile(r"call for paper|call for papers|\bcfp\b|conference|konferensi|"
                 r"journal|jurnal|scopus|sinta|prosiding", re.I)
DOSEN = re.compile(r"dosen|lecturer|guru besar|sertifikasi dosen", re.I)
SEKOLAH = re.compile(r"\b(SD|SMP|SMA|SMK|MTs|siswa|pelajar)\b")
KAMPUS = re.compile(r"mahasiswa|universitas|kampus|politeknik|kuliah|sarjana|\bS1\b|\bD3\b|\bD4\b", re.I)


def now():
    return igw.now()


def log(msg):
    line = f"[{now():%Y-%m-%d %H:%M:%S}] {msg}"
    if sys.stdout.isatty():
        print(line, flush=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    with (LOGS / "nightly.log").open("a") as f:
        f.write(line + "\n")


def _resilient_dns() -> None:
    """The home DNS server drops a lookup now and then; python has no retry of its own."""
    original = socket.getaddrinfo

    def wrapper(host, port, family=0, kind=0, proto=0, flags=0):
        last = None
        for i in range(4):
            try:
                return original(host, port, family, kind, proto, flags)
            except socket.gaierror as e:
                last = e
                time.sleep(0.6 * (i + 1))
        raise last

    socket.getaddrinfo = wrapper


def with_retry(fn, tries=3, delay=6, label="google"):
    """DNS on a home line drops out now and then; a retry costs less than a lost run."""
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as e:
            last = e
            log(f"  {label} gagal {i + 1}/{tries}: {type(e).__name__} {str(e)[:70]}")
            time.sleep(delay * (i + 1))
    raise last


STATUS_FILE = DATA / "run-status.json"


def status(state, **kw):
    """One small file the desktop indicator reads; it must never raise."""
    data = {"state": state, "updated": now().isoformat(timespec="seconds")}
    data.update(kw)
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        STATUS_FILE.write_text(json.dumps(data, ensure_ascii=False))
    except Exception:
        pass


def load_state():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text())
        except Exception:
            pass
    return {}


def save_state(d):
    DATA.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(d, indent=1))


# ------------------------------------------------------------------ google
def creds():
    if not TOKEN.exists():
        raise SystemExit("token google tidak ada, jalankan setup.py")
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    info = json.loads(TOKEN.read_text())
    c = Credentials.from_authorized_user_info(info, info.get("scopes"))
    if not c.valid:
        c.refresh(Request())
        info["token"] = c.token
        TOKEN.write_text(json.dumps(info, indent=1))
    return c


def sheets():
    from googleapiclient.discovery import build
    return build("sheets", "v4", credentials=creds(), cache_discovery=False)


def gmail():
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=creds(), cache_discovery=False)


HEADERS = ["ID", "Found", "Category", "Summary", "Account", "Link", "Deadline",
           "Days left", "Score", "Text source", "Status"]
LABEL = {"lomba": "competition", "cfp": "cfp", "magang": "internship", "loker": "job"}


def _drive():
    from googleapiclient.discovery import build
    return build("drive", "v3", credentials=creds(), cache_discovery=False)


def find_sheet():
    """Cari spreadsheet yang sudah pernah dibuat supaya tidak dobel."""
    try:
        q = ("name = 'Radar Info IG' and "
             "mimeType = 'application/vnd.google-apps.spreadsheet' and trashed = false")
        r = _drive().files().list(q=q, fields="files(id,webViewLink)", pageSize=5).execute()
        f = r.get("files", [])
        if f:
            return f[0]["id"], f[0].get("webViewLink") or f"https://docs.google.com/spreadsheets/d/{f[0]['id']}"
    except Exception as e:
        log(f"cari sheet gagal: {str(e)[:70]}")
    return None, None


def ensure_sheet():
    if SHEET_CFG.exists():
        cfg = json.loads(SHEET_CFG.read_text())
        return cfg["id"], cfg["url"]
    sid, url = find_sheet()
    if sid:
        SHEET_CFG.write_text(json.dumps({"id": sid, "url": url}, indent=1))
        log(f"pakai sheet yang sudah ada: {url}")
        return sid, url

    svc = sheets()
    body = {"properties": {"title": "Radar Info IG"},
            "sheets": [{"properties": {"title": "Tracker"}}]}
    sh = svc.spreadsheets().create(
        body=body, fields="spreadsheetId,spreadsheetUrl,sheets.properties.sheetId").execute()
    sid, url = sh["spreadsheetId"], sh["spreadsheetUrl"]
    sheet_id = sh["sheets"][0]["properties"].get("sheetId", 0)
    svc.spreadsheets().values().update(
        spreadsheetId=sid, range="Tracker!A1:K1",
        valueInputOption="RAW", body={"values": [HEADERS]}).execute()
    try:
        svc.spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": [
            {"updateSheetProperties": {"properties": {"sheetId": sheet_id,
                                                      "gridProperties": {"frozenRowCount": 1}},
                                       "fields": "gridProperties.frozenRowCount"}},
            {"repeatCell": {"range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1},
                            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                            "fields": "userEnteredFormat.textFormat.bold"}},
            {"setBasicFilter": {"filter": {"range": {"sheetId": sheet_id, "startRowIndex": 0,
                                                     "startColumnIndex": 0, "endColumnIndex": 11}}}},
        ]}).execute()
    except Exception as e:
        log(f"format sheet dilewati: {str(e)[:80]}")
    SHEET_CFG.write_text(json.dumps({"id": sid, "url": url}, indent=1))
    log(f"sheet baru dibuat: {url}")
    return sid, url


SHEET_TITLE = "Radar Info IG"
SHEET_SUB = "info lomba, call for paper, magang, dan loker, hasil panen malam"
STATUS_LIST = ["new", "review", "applied", "skipped", "expired"]
HEADER_ROW = 3
FIRST_DATA = 4


def sheet_ids(svc, sid):
    try:
        r = svc.spreadsheets().values().get(
            spreadsheetId=sid, range=f"Tracker!A{FIRST_DATA}:A").execute()
        return {row[0] for row in r.get("values", []) if row}
    except Exception:
        return set()


def sheet_append(svc, sid, rows):
    if not rows:
        return
    svc.spreadsheets().values().append(
        spreadsheetId=sid, range=f"Tracker!A{HEADER_ROW}",
        valueInputOption="USER_ENTERED", insertDataOption="INSERT_ROWS",
        body={"values": rows}).execute()


def setup_sheet(svc, sid, sheet_id):
    """Title row, styled header, wrapped summary, dropdown status. Safe to repeat."""
    values = svc.spreadsheets().values().get(
        spreadsheetId=sid, range="Tracker!A1:K400").execute().get("values", [])
    first = (values[0][0] if values and values[0] else "")
    if first != SHEET_TITLE:
        # Old layout had the header on row 1: keep the data, move it down one row.
        body = [v for v in values if v and v[0] != "ID"]
        new = [[SHEET_TITLE], [SHEET_SUB], HEADERS] + body
        svc.spreadsheets().values().clear(spreadsheetId=sid, range="Tracker!A1:K500").execute()
        svc.spreadsheets().values().update(
            spreadsheetId=sid, range="Tracker!A1", valueInputOption="RAW",
            body={"values": new}).execute()
        log(f"sheet: layout baru, {len(body)} baris dipindah ke bawah judul")

    reqs = [
        {"mergeCells": {"range": {"sheetId": sheet_id, "startRowIndex": 0,
                                  "endRowIndex": 1, "startColumnIndex": 0,
                                  "endColumnIndex": 11}, "mergeType": "MERGE_ALL"}},
        {"updateDimensionProperties": {
            "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": 0, "endIndex": 1},
            "properties": {"pixelSize": 52}, "fields": "pixelSize"}},
        {"repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1,
                      "startColumnIndex": 0, "endColumnIndex": 11},
            "cell": {"userEnteredFormat": {
                "textFormat": {"fontSize": 20, "bold": True},
                "verticalAlignment": "MIDDLE",
                "wrapStrategy": "WRAP"}},
            "fields": "userEnteredFormat(textFormat,verticalAlignment,wrapStrategy)"}},
        {"repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 2,
                      "startColumnIndex": 0, "endColumnIndex": 11},
            "cell": {"userEnteredFormat": {
                "textFormat": {"bold": True, "fontSize": 11,
                               "foregroundColor": {"red": 0.13, "green": 0.15,
                                                   "blue": 0.18}},
                "backgroundColor": {"red": 0.92, "green": 0.92, "blue": 0.92},
                "horizontalAlignment": "CENTER",
                "verticalAlignment": "MIDDLE"}},
            "fields": "userEnteredFormat(textFormat,backgroundColor,horizontalAlignment,verticalAlignment)"}},
        {"updateSheetProperties": {
            "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": HEADER_ROW}},
            "fields": "gridProperties.frozenRowCount"}},
        {"setBasicFilter": {"filter": {"range": {
            "sheetId": sheet_id, "startRowIndex": 1,
            "startColumnIndex": 0, "endColumnIndex": 11}}}},
        {"setDataValidation": {
            "range": {"sheetId": sheet_id, "startRowIndex": HEADER_ROW - 1,
                      "startColumnIndex": 10, "endColumnIndex": 11},
            "rule": {"condition": {"type": "ONE_OF_LIST",
                                   "values": [{"userEnteredValue": v} for v in STATUS_LIST]},
                     "showCustomUi": True, "strict": False}}},
        {"repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": FIRST_DATA - 1,
                      "startColumnIndex": 0, "endColumnIndex": 11},
            "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP",
                                           "verticalAlignment": "TOP"}},
            "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)"}},
    ]
    widths = [105, 92, 108, 380, 150, 95, 105, 72, 58, 92, 96]
    for i, w in enumerate(widths):
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": sheet_id, "dimension": "COLUMNS",
                      "startIndex": i, "endIndex": i + 1},
            "properties": {"pixelSize": w}, "fields": "pixelSize"}})
    try:
        svc.spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": reqs}).execute()
    except Exception as e:
        log(f"format sheet dilewati: {str(e)[:100]}")
    paint_sheet(svc, sid, sheet_id)


def paint_sheet(svc, sid, gid):
    """Warna sebaris penuh mengikuti Status, plus kolom Status tampil seperti chip di tengah."""
    def rgb(hexcode):
        h = hexcode.lstrip("#")
        return {"red": int(h[0:2], 16) / 255, "green": int(h[2:4], 16) / 255,
                "blue": int(h[4:6], 16) / 255}

    gaya = {
        "skipped": ("#EEEEEE", "#8A8A8A", "#9AA0A6", "#FFFFFF", True),
        "expired": ("#FBE9E7", "#9A6A60", "#E0A79C", "#5C2418", False),
        "review": ("#FFF7DB", "#6B5300", "#F2C94C", "#4A3A00", False),
        "applied": ("#E4F3E6", "#1E5B2A", "#7CC58A", "#12401C", False),
    }
    first_row = FIRST_DATA - 1

    try:
        info = svc.spreadsheets().get(
            spreadsheetId=sid,
            fields="sheets(properties(sheetId),conditionalFormats)").execute()
        lama = 0
        for s in info["sheets"]:
            if s["properties"]["sheetId"] == gid:
                lama = len(s.get("conditionalFormats", []))
        if lama:
            svc.spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": [
                {"deleteConditionalFormatRule": {"sheetId": gid, "index": 0}}
                for _ in range(lama)]}).execute()
            log(f"aturan warna lama dibersihkan: {lama}")
    except Exception as e:
        log(f"bersihkan warna lama dilewati: {str(e)[:90]}")

    # kolom Status: teks di tengah supaya terlihat seperti label
    tengah = {"repeatCell": {
        "range": {"sheetId": gid, "startRowIndex": first_row,
                  "startColumnIndex": 10, "endColumnIndex": 11},
        "cell": {"userEnteredFormat": {"horizontalAlignment": "CENTER",
                                       "verticalAlignment": "MIDDLE",
                                       "textFormat": {"fontSize": 9}}},
        "fields": "userEnteredFormat(horizontalAlignment,verticalAlignment,textFormat.fontSize)"}}

    rules = []
    for status, (row_bg, row_fg, chip_bg, chip_fg, coret) in gaya.items():
        kondisi = {"type": "CUSTOM_FORMULA",
                   "values": [{"userEnteredValue": f'=$K{FIRST_DATA}="{status}"'}]}
        rules.append({"addConditionalFormatRule": {"rule": {
            "ranges": [{"sheetId": gid, "startRowIndex": first_row,
                        "startColumnIndex": 10, "endColumnIndex": 11}],
            "booleanRule": {"condition": kondisi, "format": {
                "backgroundColor": rgb(chip_bg),
                "textFormat": {"foregroundColor": rgb(chip_fg), "bold": True}}}}}})
        rules.append({"addConditionalFormatRule": {"rule": {
            "ranges": [{"sheetId": gid, "startRowIndex": first_row,
                        "startColumnIndex": 0, "endColumnIndex": 11}],
            "booleanRule": {"condition": kondisi, "format": {
                "backgroundColor": rgb(row_bg),
                "textFormat": {"foregroundColor": rgb(row_fg),
                               "strikethrough": coret}}}}}})
    try:
        svc.spreadsheets().batchUpdate(
            spreadsheetId=sid, body={"requests": [tengah] + rules}).execute()
        log(f"warna status dipasang: {len(gaya)} status")
    except Exception as e:
        log(f"warna status dilewati: {str(e)[:120]}")


# ------------------------------------------------------------------ teks
def clean(t):
    return re.sub(r"\s+", " ", t or "").strip()


def ocr_images(session, recs):
    """OCR poster untuk caption tipis. Simpan hasil ke rec['ocr']."""
    n = 0
    for r in recs:
        if len(r.get("caption", "")) >= 140 or not r.get("img"):
            continue
        if n >= 8:
            break
        try:
            b64 = session.page.evaluate(
                """async (u) => {
                  const r = await fetch(u); const b = await r.arrayBuffer();
                  const a = new Uint8Array(b); let s = '';
                  for (let i = 0; i < a.length; i += 8192)
                    s += String.fromCharCode.apply(null, a.subarray(i, i + 8192));
                  return btoa(s);
                }""", r["img"])
            raw = base64.b64decode(b64)
            with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
                f.write(raw)
                p = f.name
            txt = subprocess.run(["tesseract", p, "stdout", "-l", "ind+eng", "--psm", "6"],
                                 capture_output=True, text=True, timeout=60).stdout
            Path(p).unlink(missing_ok=True)
            txt = clean(txt)
            if len(txt) > 40:
                r["ocr"] = txt[:1200]
                r["caption"] = clean(r["caption"] + " [OCR] " + txt)[:1400]
                n += 1
                log(f"      ocr {r['shortcode']}: {len(txt)} char")
        except Exception as e:
            log(f"      ocr gagal {r.get('shortcode')}: {str(e)[:60]}")
    return n


def persist_ocr(rows):
    """Tulis balik caption yang sudah diperkaya OCR ke posts.jsonl."""
    up = {r["shortcode"]: r["caption"] for r in rows if r.get("ocr")}
    if not up or not igw.POSTS.exists():
        return 0
    lines, n = [], 0
    for line in igw.POSTS.read_text(errors="ignore").split("\n"):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("shortcode") in up:
            rec["caption"] = up[rec["shortcode"]]
            rec["ocr"] = True
            n += 1
        lines.append(json.dumps(rec, ensure_ascii=False))
    igw.POSTS.write_text("\n".join(lines) + "\n")
    return n


def kategori(t):
    k = []
    if LOMBA.search(t):
        k.append("lomba")
    if CFP.search(t):
        k.append("cfp")
    if BEASISWA.search(t):
        k.append("beasiswa")
    if MAGANG.search(t):
        k.append("magang")
    if not k and re.search(r"loker|lowongan|hiring", t, re.I):
        k.append("loker")
    return k


def skor(rec, dl_dt):
    t = rec["caption"]
    s = 0
    if TECH.search(t):
        s += 3
    if BEASISWA.search(t):
        s += 3
    if MAGANG_IT.search(t):
        s += 2
    if LOMBA.search(t) and TECH.search(t):
        s += 2
    if CFP.search(t) and TECH.search(t):
        s += 1
    if KAMPUS.search(t):
        s += 1
    if re.search(r"gratis|free|tanpa biaya", t, re.I):
        s += 1
    if dl_dt:
        sisa = (dl_dt - now()).days
        if 0 <= sisa <= 7:
            s += 2
        elif 8 <= sisa <= 30:
            s += 1
    if DOSEN.search(t) and not KAMPUS.search(t):
        s -= 4
    if SEKOLAH.search(t) and not KAMPUS.search(t):
        s -= 5
    return s


def sisa_hari(dl_dt):
    if not dl_dt:
        return ""
    return str((dl_dt.date() - now().date()).days)


# ------------------------------------------------------------------ email
BULAN_NAMA = {"jan": "Jan", "feb": "Feb", "mar": "Mar", "apr": "Apr", "mei": "Mei", "jun": "Jun",
              "jul": "Jul", "agu": "Agu", "aug": "Agu", "sep": "Sep", "okt": "Okt", "oct": "Okt",
              "nov": "Nov", "des": "Des", "dec": "Des"}
RANGE_RE = re.compile(
    r"(\d{1,2})\s*(jan\w*|feb\w*|mar\w*|apr\w*|mei|may|jun\w*|jul\w*|agu\w*|aug\w*|"
    r"sep\w*|okt\w*|oct\w*|nov\w*|des\w*|dec\w*)\s*(?:-|–|s/d|sd|sampai|hingga|to)\s*"
    r"(\d{1,2})\s*(jan\w*|feb\w*|mar\w*|apr\w*|mei|may|jun\w*|jul\w*|agu\w*|aug\w*|"
    r"sep\w*|okt\w*|oct\w*|nov\w*|des\w*|dec\w*)\s*(\d{4})?", re.I)


def regist_window(text):
    """Registration start and end when the caption spells out a range."""
    m = RANGE_RE.search(text or "")
    if not m:
        return "", ""
    d1, m1, d2, m2, year = m.groups()
    year = year or str(now().year)
    start = f"{int(d1)} {BULAN_NAMA[m1[:3].lower()]}"
    end = f"{int(d2)} {BULAN_NAMA[m2[:3].lower()]} {year}"
    return start, end


EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u2B00-\u2BFF]+")
CTA_RE = re.compile(
    r"^(?:komen\s*[\"\'“”]?mau[\"\'“”]?\s*(?:kami\s+kirim\s+link\s+daftarnya)?|"
    r"baca\s+caption|swipe(?:\s+untuk\s+lihat)?|link\s+di\s+bio|"
    r"save\s+post|share\s+post)[^\w]{0,8}", re.I)


def headline(text, limit=90):
    """One clean line for a title: no emoji soup, no CTA prefix, cut on a word."""
    t = clean(text)
    t = EMOJI_RE.sub(" ", t)
    t = re.sub(r"\s*[|•·]+\s*", " · ", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" -·|")
    for _ in range(3):
        t2 = CTA_RE.sub("", t).strip(" -·|:,")
        if t2 == t:
            break
        t = t2
    if len(t) > limit:
        cut = t[:limit]
        space = cut.rfind(" ")
        t = (cut[:space] if space > 40 else cut) + "…"
    return t


PRIZE_RE = re.compile(
    r"(?:total\s+)?(?:hadiah|prize\s?pool|prizepool|insentif|senilai)[^.\n]{0,50}?"
    r"(Rp\s?[\d.,]+(?:\s?(?:juta|jt|ribu|miliar))?|jutaan\s+rupiah|"
    r"[\d.,]+\s?(?:juta|jt|miliar))", re.I)
ORG_RE = re.compile(
    r"(?:diselenggarakan oleh|dipersembahkan oleh|organized by|hosted by|"
    r"dalam rangka[^.\n]{0,40}?oleh)\s+([A-Z][\w&.\-]*(?:\s+[A-Z][\w&.\-]*){0,4})")


def prize_of(text):
    m = PRIZE_RE.search(text or "")
    return re.sub(r"\s+", " ", m.group(0)).strip()[:60] if m else ""


def organizer_of(text):
    m = ORG_RE.search(text or "")
    return m.group(1).strip()[:40] if m else ""


def wa_text(item, first_line):
    cap = item.get("caption", "")
    kat = ", ".join(LABEL.get(k, k) for k in item["kategori"])
    start, end = regist_window(cap)
    when = f"Daftar: {start} - {end}" if start else (
        f"Tutup: {item['tenggat']}" if item.get("tenggat") else "Tenggat: tidak tertulis")
    sisa = str(item.get("sisa") or "")
    if sisa.isdigit() and int(sisa) >= 0:
        when += f" (sisa {sisa} hari)"
    elif sisa.startswith("-"):
        when += " (sudah lewat)"
    lines = [f"*{first_line}*", f"{kat} · skor {item['skor']}", when]
    prize = prize_of(cap)
    if prize:
        lines.append(f"Hadiah: {prize}")
    org = organizer_of(cap)
    if org:
        lines.append(f"Oleh: {org}")
    lines.append(item["url"])
    return "\n".join(lines)


def save_poster(shortcode, url):
    """Instagram CDN links expire, so catch the bytes while the crawl is fresh."""
    if not url:
        return ""
    out = DATA / "wa-img" / f"{shortcode}.jpg"
    if out.exists() and out.stat().st_size > 1000:
        return str(out)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=30) as r:
            data = r.read()
        if len(data) < 1000:
            return ""
        out.write_bytes(data)
        return str(out)
    except Exception as e:
        log(f"      poster {shortcode} gagal: {str(e)[:60]}")
        return ""


def wa_push(items, sheet_url):
    """Build the WhatsApp queue: poster first, then a short text, per lead."""
    queue = []
    for i in items[:25]:
        title = headline(i["caption"])
        queue.append({"shortcode": i["shortcode"], "img": i.get("img", ""),
                      "file": save_poster(i["shortcode"], i.get("img", "")),
                      "title": title, "text": wa_text(i, title)})
    if sheet_url:
        queue.append({"shortcode": "tracker", "img": "",
                      "text": f"Semua lead malam ini masuk ke sheet:\n{sheet_url}"})
    if not queue:
        return 0
    DATA.mkdir(parents=True, exist_ok=True)
    old = []
    if (DATA / "wa-queue.json").exists():
        try:
            old = json.loads((DATA / "wa-queue.json").read_text())
        except Exception:
            old = []
    have = {q["shortcode"] for q in old}
    merged = old + [q for q in queue if q["shortcode"] not in have]
    (DATA / "wa-queue.json").write_text(json.dumps(merged, ensure_ascii=False, indent=1))
    return len(merged) - len(old)


def build_email(items, run_info):
    tgl = now().strftime("%d %b %Y")
    baru = [i for i in items]
    baru.sort(key=lambda x: (x["dl_dt"] is None, x["dl_dt"] or now(), -x["skor"]))
    rows = []
    for i in baru[:25]:
        dl = i["dl_dt"].strftime("%d %b %Y") if i["dl_dt"] else "-"
        rows.append(f"""
        <tr>
          <td style="padding:8px 10px;border-bottom:1px solid #ddd;font-size:13px">
            <a href="{i['url']}" style="color:#000">{i['ringkas']}</a><br>
            <span style="color:#666;font-size:12px">@{i['username']} &middot;
            {', '.join(LABEL.get(k, k) for k in i['kategori'])}
            &middot; score {i['skor']}</span>
          </td>
          <td style="padding:8px 10px;border-bottom:1px solid #ddd;font-size:13px;white-space:nowrap">{dl}</td>
          <td style="padding:8px 10px;border-bottom:1px solid #ddd;font-size:13px;white-space:nowrap">{i['sisa']}</td>
        </tr>""")
    html = f"""<div style="font-family:Arial,Helvetica,sans-serif;color:#111;max-width:720px">
<p style="font-size:14px">IG radar, {tgl}. {len(items)} new leads survived the filter out of
{run_info['diperiksa']} posts read tonight.</p>
<table style="border-collapse:collapse;width:100%">
<tr><th align="left" style="padding:6px 10px;border-bottom:2px solid #000;font-size:12px">Lead</th>
<th align="left" style="padding:6px 10px;border-bottom:2px solid #000;font-size:12px">Deadline</th>
<th align="left" style="padding:6px 10px;border-bottom:2px solid #000;font-size:12px">Days left</th></tr>
{''.join(rows)}
</table>
<p style="font-size:12px;color:#555">Tracker: <a href="{run_info.get('sheet_url','')}" style="color:#000">
{run_info.get('sheet_url','')}</a><br>
Deadlines come from the caption or from OCR of the poster, so a campaign that runs in rounds can
read wrong. Check the original post before applying. Lecturer-only and school-only posts are
dropped.</p>
</div>"""
    subj = f"IG radar {tgl}: {len(items)} new leads"
    return subj, html


def _secret(v):
    """himalaya boleh menyimpan password sebagai { command = "cat ..." }."""
    if isinstance(v, dict):
        cmd = v.get("command") or v.get("cmd")
        if cmd:
            return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()
        return ""
    return str(v)


def _smtp_cfg():
    import tomllib
    p = Path.home() / ".config" / "himalaya" / "config.toml"
    cfg = tomllib.loads(p.read_text())
    a = cfg["accounts"]["azra"]
    server = a["smtp"]["server"].replace("smtps://", "")
    host, port = server.split(":")
    plain = a["smtp"]["sasl"]["plain"]
    return {"host": host, "port": int(port),
            "user": plain["username"], "pass": _secret(plain["password"]),
            "from": a["email"]}


def kirim(subj, html):
    """Kirim lewat SMTP Gmail akun azra. Balik ke Gmail API kalau SMTP tidak siap."""
    import smtplib
    from email.message import EmailMessage
    c = _smtp_cfg()
    m = EmailMessage()
    m["From"] = f"Hudaya Azra <{c['from']}>"
    m["To"] = EMAIL_TO
    m["Subject"] = subj
    plain = re.sub(r"<[^>]+>", " ", html)
    m.set_content(re.sub(r"\s+", " ", plain)[:4000])
    m.add_alternative(html, subtype="html")
    with smtplib.SMTP_SSL(c["host"], c["port"], timeout=45) as s:
        s.login(c["user"], c["pass"])
        s.send_message(m)
    return "smtp"


# ------------------------------------------------------------------ panen
def target_list():
    f = TARGETS if TARGETS.exists() else DATA / "targets-nighty.txt"
    lines = [l.strip() for l in f.read_text().split("\n") if l.strip() and not l.startswith("#")]
    users = [l.split(":", 1)[1] for l in lines if l.lower().startswith("user:")]
    tags = [l.split(":", 1)[1] for l in lines if l.lower().startswith("tag:")]
    return users, tags


def panen(menit):
    users, tags = target_list()
    random.shuffle(users)
    ambil = max(4, int(len(users) * random.uniform(0.6, 0.85)))
    users = users[:ambil]
    tags = random.sample(tags, min(len(tags), 2)) if tags else []
    log(f"target malam ini: {len(users)} akun, {len(tags)} tag")
    batas = now() + timedelta(minutes=menit)
    semua, diperiksa = [], 0
    jeda_panjang = random.randint(1, 2)
    with igw.Session("offscreen", quiet=True) as s:
        if not s.logged_in():
            log("sesi login tidak ada, berhenti")
            return [], 0
        for i, u in enumerate(users + ["#" + t for t in tags], 1):
            if now() > batas:
                log("batas durasi tercapai, stop")
                break
            try:
                if u.startswith("#"):
                    rows, err = igw.collect_tag(s, u[1:], 30, random.randint(3, 5))
                else:
                    rows, err = igw.collect_user(s, u, 18, random.randint(2, 4))
            except SystemExit as e:
                log(f"stop: {e}")
                break
            except Exception as e:
                log(f"{u}: error {str(e)[:80]}")
                continue
            if err:
                log(f"{u}: {err}")
                continue
            baru = igw.save_posts(rows)
            diperiksa += len(rows)
            semua.extend(rows)
            log(f"  {u}: {len(rows)} post, {baru} baru")
            status("running", step=u.lstrip("#"), post=diperiksa,
                   akun=i, target=len(users) + len(tags))
            if i % 4 == 0 and jeda_panjang:
                p = random.uniform(*LONG_PAUSE)
                log(f"  jeda panjang {p/60:.1f} menit")
                time.sleep(p)
                jeda_panjang -= 1
            else:
                time.sleep(random.uniform(4, 14))
    return semua, diperiksa


KATA = {"lomba": "Lomba", "cfp": "Call for paper", "magang": "Magang", "loker": "Lowongan"}


def friendly(item):
    """A sentence a person can scan, built only from what the caption states."""
    cap = item.get("caption", "")
    title = headline(cap, 70).rstrip("…")
    kind = KATA.get((item.get("kategori") or ["lomba"])[0], "Info")
    bits = [f"{kind}: {title}"]
    org = organizer_of(cap)
    if org:
        bits.append(f"oleh {org}")
    prize = prize_of(cap)
    if prize:
        bits.append(f"hadiah {prize}")
    start, end = regist_window(cap)
    if start:
        bits.append(f"daftar {start} - {end}")
    elif item.get("tenggat"):
        bits.append(f"tutup {item['tenggat']}")
    if str(item.get("sisa", "")).isdigit():
        bits.append(f"sisa {item['sisa']} hari")
    return " · ".join(bits)[:300]


def saring(rows):
    seen, seen_txt, out = set(), set(), []
    for r in sorted(rows, key=lambda x: x.get("taken_at") or 0, reverse=True):
        code = r.get("shortcode")
        if not code or code in seen:
            continue
        seen.add(code)
        t = r.get("caption") or ""
        if len(t) < 25:
            continue
        kat = kategori(t)
        if not kat:
            continue
        dl, dl_dt = igw.deadline_of(t)
        if dl_dt and dl_dt < now() - timedelta(days=1):
            continue
        sc = skor(r, dl_dt)
        if sc < 5:
            continue
        key = re.sub(r"\W+", "", t[:200].lower())
        if key in seen_txt:
            continue
        seen_txt.add(key)
        out.append({**r, "kategori": kat, "tenggat": dl, "dl_dt": dl_dt,
                    "skor": sc, "sisa": sisa_hari(dl_dt),
                    "ringkas": clean(t)[:150]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", action="store_true", help="lewati tunggu acak")
    ap.add_argument("--dry-run", action="store_true", help="tanpa sheet dan email")
    ap.add_argument("--minutes", type=int, default=None)
    ap.add_argument("--pages", type=int, default=None, help="halaman maksimum untuk run ini")
    ap.add_argument("--no-email", action="store_true", help="jangan kirim email")
    ap.add_argument("--wa-limit", type=int, default=25, help="maksimum lead ke WhatsApp")
    a = ap.parse_args()

    if not a.now:
        tunggu = random.randint(*START_WINDOW) * 60 + random.randint(0, 59)
        log(f"tidur {tunggu/60:.1f} menit dulu (mulai sekitar "
            f"{(now() + timedelta(seconds=tunggu)):%H:%M})")
        time.sleep(tunggu)

    menit = a.minutes or random.randint(*DURATION)
    if a.pages:
        igw.MAX_PAGES_PER_RUN = a.pages
    _resilient_dns()
    log(f"=== mulai, rencana kerja {menit} menit ===")
    status("running", step="mulai", menit=menit, post=0, lead=0)
    try:
        rows, diperiksa = panen(menit)
        log(f"terkumpul {len(rows)} post, {diperiksa} dibaca")
        if not rows:
            log("tidak ada data, selesai tanpa kirim")
            return

        # OCR untuk caption tipis, pakai sesi baru singkat
        tipis = [r for r in rows if len(r.get("caption", "")) < 140 and r.get("img")]
        if tipis:
            try:
                with igw.Session("offscreen", quiet=True) as s:
                    ocr_images(s, tipis)
                log(f"ocr tulis balik: {persist_ocr(tipis)} record")
            except Exception as e:
                log(f"ocr dilewati: {str(e)[:80]}")

        items = saring(rows)
        log(f"lolos saring: {len(items)}")

        run_info = {"diperiksa": diperiksa, "sheet_url": ""}
        if not a.dry_run:
            # Sheet and mail fail independently: a broken sheet must not eat the email.
            try:
                sid, url = with_retry(ensure_sheet, label="sheet")
                run_info["sheet_url"] = url
                svc = sheets()
                props = svc.spreadsheets().get(
                    spreadsheetId=sid,
                    fields="sheets(properties(sheetId,title))").execute()
                gid = next((s["properties"]["sheetId"] for s in props["sheets"]
                            if s["properties"]["title"] == "Tracker"), 0)
                with_retry(lambda: setup_sheet(svc, sid, gid), label="format sheet")
                ada = with_retry(lambda: sheet_ids(svc, sid), label="baca sheet")
                baru = [i for i in items if i["shortcode"] not in ada]
                rows_out = [[i["shortcode"], now().strftime("%Y-%m-%d"),
                             ", ".join(LABEL.get(k, k) for k in i["kategori"]), friendly(i),
                             "@" + (i["username"] or ""),
                             f'=HYPERLINK("{i["url"]}","buka post")',
                             i["tenggat"], i["sisa"], i["skor"],
                             "ocr" if i.get("ocr") else "caption", "new"] for i in baru]
                with_retry(lambda: sheet_append(svc, sid, rows_out), label="tulis sheet")
                log(f"sheet: {len(rows_out)} baru")
                items = baru
            except Exception as e:
                log(f"sheet dilewati: {type(e).__name__} {str(e)[:80]}")
                if SHEET_CFG.exists():
                    run_info["sheet_url"] = json.loads(SHEET_CFG.read_text()).get("url", "")

        if items:
            subj, html = build_email(items, run_info)
            if a.dry_run:
                (DATA / "email-terakhir.html").write_text(html)
                log(f"dry-run: email disimpan di {DATA/'email-terakhir.html'}")
            elif a.no_email:
                log("email dilewati (--no-email)")
            elif not EMAIL_TO:
                log("email dilewati (RADAR_EMAIL kosong)")
            else:
                mid = with_retry(lambda: kirim(subj, html), label="email")
                log(f"email terkirim via {mid} ke {EMAIL_TO}")

        # WhatsApp: poster first, then the short text, one lead at a time. Leftover
        # queue entries still go out on runs that found nothing new.
        if not a.dry_run:
            state = DATA / "wa.json"
            linked = json.loads(state.read_text()) if state.exists() else {}
            if linked.get("group_id"):
                if items:
                    added = wa_push(items, run_info.get("sheet_url", ""))
                    log(f"wa: {added} lead masuk antrean")
                pending = 0
                queue_file = DATA / "wa-queue.json"
                if queue_file.exists():
                    try:
                        pending = len(json.loads(queue_file.read_text()))
                    except Exception:
                        pending = 0
                if not pending:
                    log("wa: antrean kosong")
                else:
                    node = subprocess.run(
                        ["node", "wa_send.js", "--limit", str(a.wa_limit)],
                        cwd=str(HERE / "wa"), capture_output=True, text=True, timeout=2400)
                    for line in (node.stdout or "").strip().split("\n")[-8:]:
                        log(f"  wa: {line}")
                    if node.returncode != 0:
                        log(f"  wa: keluar {node.returncode} {(node.stderr or '').strip()[:120]}")
            else:
                log("wa: sesi atau grup belum ada, kiriman dilewati")

        status("idle", step="selesai", post=diperiksa, lead=len(items),
               terakhir=now().strftime("%H:%M"))
        st = load_state()
        st.update({"terakhir": now().isoformat(), "post_dibaca": diperiksa,
                   "info_baru": len(items), "sheet": run_info.get("sheet_url", "")})
        save_state(st)
        log("=== selesai ===")
    except SystemExit as e:
        log(f"berhenti: {e}")
    except Exception:
        log("ERROR:\n" + traceback.format_exc()[-1500:])


if __name__ == "__main__":
    main()
