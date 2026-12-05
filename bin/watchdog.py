#!/usr/bin/env python3
"""Kalau semalam tidak ada run sukses, kabari lewat email dan notifikasi desktop."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
VENV_PY = HERE / ".venv" / "bin" / "python"
if VENV_PY.exists() and not os.environ.get("IGW_VENV"):
    os.environ["IGW_VENV"] = "1"
    os.execv(str(VENV_PY), [str(VENV_PY), __file__, *sys.argv[1:]])

sys.path.insert(0, str(HERE))
import igw  # noqa: E402
import nightly  # noqa: E402

STATE = HERE / "data" / "nightly-state.json"
LIMIT = timedelta(hours=26)


def notify(title, body):
    subprocess.run(
        ["notify-send", "-a", "Radar IG", "-i", "dialog-warning-symbolic", title, body],
        capture_output=True,
        env={**__import__("os").environ, "DISPLAY": ":0"},
    )


def main() -> int:
    if not STATE.exists():
        notify("Radar IG", "belum pernah jalan")
        return 1
    last = json.loads(STATE.read_text()).get("terakhir")
    if not last:
        notify("Radar IG", "state kosong, belum pernah jalan")
        return 1
    umur = nightly.now() - datetime.fromisoformat(last)
    if umur < LIMIT:
        print(f"aman: run terakhir {umur.total_seconds() / 3600:.1f} jam lalu")
        return 0
    jam = umur.total_seconds() / 3600
    pesan = (f"Radar IG tidak jalan sejak {last[:16]}. Sudah {jam:.0f} jam. "
             f"Cek logs/nightly.log dan pastikan laptop tidak tidur.")
    notify("Radar IG diam", pesan)
    try:
        nightly.kirim("Radar IG tidak jalan", f"<p>{pesan}</p>")
    except Exception as e:
        print("email gagal:", e)
    print("ALERT:", pesan)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
