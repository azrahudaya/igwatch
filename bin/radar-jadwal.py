#!/usr/bin/env python3
"""Draw random crawl slots for the day and start the radar when one comes due.

Cron calls `tick` every minute. The first tick of a new day draws one slot for the
day window and one for the night window, each at a random minute, then adds a random
delay before the crawl starts. A slot missed while the laptop was off still runs
later the same day, again after a random delay, so start times never repeat.
"""
import json
import os
import random
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
DATA = HERE / "data"
PLAN = DATA / "jadwal.json"
PID = DATA / "radar.pid"
LOG = HERE / "logs" / "jadwal.log"
WIB = timezone(timedelta(hours=7))

WINDOWS = [("siang", 9, 15), ("malam", 19, 23)]  # name, first hour, last hour
GRACE_HOURS = 6      # a slot still runs this long after its planned minute
DELAY_MIN = (1, 18)  # minutes added to the planned minute before the crawl starts
SUNDAY = 6           # Sunday night becomes the deeper weekly run

FLAGS = {
    "siang": ["--now", "--minutes", "18", "--pages", "20", "--no-email", "--wa-limit", "12"],
    "malam": ["--now", "--wa-limit", "25"],
    "mingguan": ["--now", "--minutes", "45", "--pages", "55", "--wa-limit", "25"],
}


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    line = f"[{datetime.now(WIB):%Y-%m-%d %H:%M:%S}] {msg}"
    with LOG.open("a") as f:
        f.write(line + "\n")


def save(plan):
    DATA.mkdir(parents=True, exist_ok=True)
    PLAN.write_text(json.dumps(plan, indent=1))


def load():
    try:
        return json.loads(PLAN.read_text())
    except Exception:
        return {}


def new_plan(today):
    sesi = []
    for nama, jam_awal, jam_akhir in WINDOWS:
        menit = random.randint(jam_awal * 60, jam_akhir * 60 + 59)
        jenis = "mingguan" if nama == "malam" and today.weekday() == SUNDAY else nama
        rencana = today.replace(hour=menit // 60, minute=menit % 60,
                                second=random.randint(0, 59), microsecond=0)
        sesi.append({"jenis": jenis, "rencana": rencana.isoformat(timespec="seconds"),
                     "tunda": "", "mulai": "", "catatan": ""})
    return {"tanggal": today.strftime("%Y-%m-%d"), "sesi": sesi}


def pid_alive():
    try:
        pid = int(PID.read_text().strip())
    except Exception:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        return "nightly.py" in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="ignore")
    except Exception:
        return False


def start(sesi, now, plan):
    sesi["mulai"] = now.isoformat(timespec="seconds")
    save(plan)
    log(f"{sesi['jenis']}: mulai {now:%H:%M}")
    env = dict(os.environ, RADAR_LABEL=f"Radar IG {sesi['jenis']}")
    with LOG.open("a") as f:
        subprocess.Popen([str(HERE / "bin" / "run-radar.sh"), *FLAGS[sesi["jenis"]]],
                         cwd=str(HERE), env=env, stdout=f, stderr=f,
                         start_new_session=True)


def tick():
    now = datetime.now(WIB)
    plan = load()
    if plan.get("tanggal") != now.strftime("%Y-%m-%d"):
        plan = new_plan(now)
        save(plan)
        log("rencana " + plan["tanggal"] + ": " +
            ", ".join(f"{s['jenis']} {s['rencana'][11:16]}" for s in plan["sesi"]))
    if pid_alive():
        return 0
    for sesi in plan["sesi"]:
        if sesi["mulai"]:
            continue
        rencana = datetime.fromisoformat(sesi["rencana"])
        if now < rencana:
            continue
        if now - rencana > timedelta(hours=GRACE_HOURS):
            sesi["mulai"] = "lewat"
            sesi["catatan"] = "terlewat, laptop mati"
            save(plan)
            log(f"{sesi['jenis']}: rencana {rencana:%H:%M} terlewat")
            continue
        if not sesi["tunda"]:
            tunda = now + timedelta(minutes=random.randint(*DELAY_MIN))
            sesi["tunda"] = tunda.isoformat(timespec="seconds")
            save(plan)
            log(f"{sesi['jenis']}: jadwal {rencana:%H:%M}, mulai {tunda:%H:%M}")
            return 0
        if now < datetime.fromisoformat(sesi["tunda"]):
            return 0
        start(sesi, now, plan)
        return 0
    return 0


def status():
    plan = load()
    print(plan.get("tanggal", "-"))
    for sesi in plan.get("sesi", []):
        print(f"  {sesi['jenis']:9} rencana {sesi['rencana'][11:16]}"
              f"  tunda {sesi['tunda'][11:16] if sesi['tunda'] else '-':5}"
              f"  mulai {sesi['mulai'][11:16] if sesi['mulai'] else '-'}"
              f"  {sesi['catatan']}")
    print("  jalan" if pid_alive() else "  diam")
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tick"
    if cmd == "tick":
        return tick()
    if cmd == "status":
        return status()
    if cmd == "plan":
        plan = new_plan(datetime.now(WIB))
        save(plan)
        log("rencana digambar ulang: " +
            ", ".join(f"{s['jenis']} {s['rencana'][11:16]}" for s in plan["sesi"]))
        return status()
    print("pakai: radar-jadwal.py [tick|status|plan]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
