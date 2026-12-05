# igwatch

![python](https://img.shields.io/badge/python-3.12%2B-3776ab)
![chrome](https://img.shields.io/badge/chrome-cdp-4b4b4b)
![ocr](https://img.shields.io/badge/ocr-tesseract%20ind%2Beng-5c6bc0)
![output](https://img.shields.io/badge/output-sheets%20%7C%20email%20%7C%20whatsapp-25d366)
![license](https://img.shields.io/badge/license-MIT-black)

Reads public Instagram accounts, keeps the posts that matter (competitions, call for papers,
scholarships, internships, tech jobs), then delivers them to a Google Sheet, an email digest and a
WhatsApp group. Runs unattended on a laptop with a Chrome profile that stays logged in.

Stack: Python 3.12, Playwright over CDP, Tesseract OCR (ind+eng), Google Sheets API, SMTP,
Node 20 with whatsapp-web.js, cron.

## problem

Information about competitions, scholarships and internships is posted on Instagram, often as a
poster with the deadline buried in the image. Reading dozens of accounts by hand every day does not
scale, and a lead that is seen two days late is a lead lost. Copying each post into WhatsApp by hand
is slower still.

igwatch crawls the accounts itself, reads poster text with OCR, scores each post against a keyword
model, and pushes only the useful ones to a tracker sheet, an email and a WhatsApp group.

## how it works

1. `igw.py` opens the target profile in a real Chrome window and records the GraphQL payloads the
   page loads, plus a DOM fallback. No password is typed and no Like, Follow or DM is sent.
2. Poster images for captions under 140 characters go through `tesseract` and the text is written
   back to the post record.
3. `saring()` labels each post (lomba, cfp, beasiswa, magang, loker), extracts the deadline and
   scores it. Posts below score 5 are dropped.
4. New shortcodes are appended to the `Tracker` sheet.
5. A run summary goes out by SMTP, capped at 25 items.
6. Leads go to the WhatsApp queue: poster image first, then a short text with category, deadline and
   link, one lead at a time with human pauses.
7. `radar-jadwal.py` draws two random slots per day and starts the run when one comes due.

## install

```bash
git clone git@github.com:azrahudaya/igwatch.git
cd igwatch
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
sudo apt install tesseract-ocr tesseract-ocr-ind
cp .env.example .env
mkdir -p data
cp targets.example.txt data/targets-nighty.txt
```

Instagram side, one manual login that the profile keeps:

```bash
bin/igw login     # Chrome opens, log in by hand, close the window
bin/igw doctor    # reports CDP port, quota and login state
```

Google Sheets: put an OAuth token with the `spreadsheets` scope at
`~/.hermes/google_token.json` or point `RADAR_GOOGLE_TOKEN` at it. The token is created once with
the desktop OAuth flow.

WhatsApp:

```bash
cd wa
PUPPETEER_SKIP_DOWNLOAD=1 npm install
node wa_login.js                     # scan the QR with the phone that will send
node wa_group.js --number 628xxxx --name "Information"   # join/lock the target group
```

## run

```bash
bin/run-radar.sh --now --minutes 18 --pages 20 --no-email --wa-limit 12
.venv/bin/python nightly.py --now --dry-run --minutes 2    # no sheet, no email, no WhatsApp
bin/radar-jadwal.py status                                 # today slots, delay, running state
bin/radar-jadwal.py tick                                   # what cron calls every minute
```

`--dry-run` writes the email HTML to `data/email-terakhir.html` instead of sending it.

## random schedule

Cron does not need fixed hours. `bin/radar-jadwal.py tick` runs every minute and does the rest:

| rule | value |
|---|---|
| day slot | random minute between 09:00 and 15:59 |
| night slot | random minute between 19:00 and 23:59 |
| Sunday night | same window, deeper run (55 pages, 45 minutes) |
| extra delay before start | 1 to 18 minutes, drawn again on every boot |
| slot missed while the laptop was off | still runs within 6 hours, with a fresh delay |
| pages per run | 20 (day), 55 (night), 180 per day hard cap |
| leads per run | up to 25, sent one by one with 25 to 80 second gaps |
| pause between accounts | 4 to 14 seconds |
| long pause | 1 or 2 per run, 2 to 7 minutes |
| accounts visited per run | random 60 to 85 percent of the list |

The result is that no two days start at the same minute, and a slow boot does not cost the run.

```
* * * * * /home/you/Projects/igwatch/bin/radar-jadwal.py tick >> /home/you/Projects/igwatch/logs/jadwal.log 2>&1
0 9,21 * * * /home/you/Projects/igwatch/bin/watchdog.py >> /home/you/Projects/igwatch/logs/watchdog.log 2>&1
```

`watchdog.py` mails an alert when no run has finished in 26 hours.

## files

| path | role |
|---|---|
| `igw.py` | Chrome session, GraphQL and DOM collection, quotas, CLI |
| `nightly.py` | OCR, filter, score, sheet, email, WhatsApp queue |
| `bin/radar-jadwal.py` | random slot drawer and cron ticker |
| `bin/run-radar.sh` | one run: status file, notification, sleep lock |
| `bin/watchdog.py` | stale run alert |
| `wa/` | whatsapp-web.js login, group join, sender |
| `harvest_following.py` | reads a following list from the IG dialog (read-only) |
| `probe.py` | endpoint diagnostics for a broken session |

## notes

- `data/`, `logs/` and `.env` stay local: they hold the WhatsApp session, the sheet id and the
  crawl history.
- Scoring is heuristic and tuned for Indonesian tech students. Adjust the regexes and the `5`
  threshold at the top of `nightly.py` for another audience.
- OCR reads the poster text, not the layout, so a deadline printed as a date grid can come out in
  the wrong order. The link to the original post is always included.

## license

MIT
