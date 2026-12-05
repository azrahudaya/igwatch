#!/usr/bin/env python3
"""Print the WhatsApp messages that are queued, without sending anything."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE / "data"


def main() -> None:
    f = DATA / "wa-queue.json"
    if not f.exists():
        print("antrean kosong, jalankan nightly.py dulu atau wa_push()")
        return
    queue = json.loads(f.read_text())
    print(f"{len(queue)} pesan dalam antrean\n")
    for i, item in enumerate(queue, 1):
        kind = "GAMBAR + TEKS" if item.get("img") else "TEKS"
        print(f"--- {i}. {kind} ({item['shortcode']})")
        print(item["text"])
        print()


if __name__ == "__main__":
    sys.exit(main())
