# Caller Info for iPhone on Mac

Shows who's calling your iPhone: country, city or region, line type (mobile, landline, VoIP, premium rate…), original carrier, time zone, whether the number is valid, and online spam reports (Tellows, ShouldIAnswer for US/Canada, and optionally IPQualityScore).

## How it works

You don't need a USB cable. Apple doesn't let a Mac watch an iPhone's calls over USB. Calls reach the Mac through **Continuity** ("Calls from iPhone"), and macOS keeps them in its call history. This program watches that history and looks up each new incoming number.

**Timing:** macOS writes a call to its history when the call **stops ringing or ends**, so the info appears then, not while the phone is still ringing.

**Hidden numbers ("No Caller ID")** can't be revealed. The network never sends the number to your phone. These calls are logged with their time.

## One-time setup

1. **iPhone:** Settings → Phone (Settings → Apps → Phone on newer iOS) → *Calls on Other Devices* → turn on, and allow your Mac.
2. **Mac:** open FaceTime → Settings → turn on *Calls from iPhone*. Both devices must use the same Apple ID and be on Wi-Fi with Bluetooth on.
3. **Mac:** System Settings → Privacy & Security → **Full Disk Access** → turn on **Terminal** (or whichever terminal app you use). Quit and reopen Terminal afterwards. Without this, macOS blocks access to the call history.
4. **Popups:** the first popup comes from "Script Editor". If none appear, go to System Settings → Notifications → Script Editor and allow notifications.

## Install

Needs macOS and Python 3.

```bash
git clone https://github.com/V8SRTHELLCAT/iphone-caller-info.git
cd iphone-caller-info
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Running it

In this folder:

```bash
.venv/bin/python caller_info.py watch
```

Leave that window open. Each incoming call shows a Mac popup and prints full details in the terminal. Calls are also saved to `call_log.csv`.

Other commands:

```bash
.venv/bin/python caller_info.py lookup +44 20 7946 0000   # check any number by hand
.venv/bin/python caller_info.py recent 10                 # look up your last 10 incoming calls
.venv/bin/python caller_info.py watch --no-popup          # terminal only
```

Numbers without a country code are read as your home country, which is detected from your Mac's region setting. To change it, add for example `--region US`.

### Optional: fraud score

For an extra check (fraud score 0–100, recent abuse, spammer, VoIP, prepaid, active), get a free API key from ipqualityscore.com (about 1,000 lookups per month) and start it like this:

```bash
IPQS_KEY=your_key_here .venv/bin/python caller_info.py watch
```

## Reading the results

- **Tellows score:** 1–3 = trustworthy, 4–6 = neutral, 7 = suspicious, 8–9 = dangerous. The score only counts if the number has ratings.
- **"Valid number: no"** means the number doesn't exist in the numbering plan. Scammers often fake (spoof) numbers like this.
- **Carrier** is the network that first issued the number. People can move numbers between networks, so it may be out of date.
- **Premium rate** numbers cost a lot to call back. Don't return those calls.

## Files

- `caller_info.py`: the watcher and commands
- `lookup.py`: number lookup and online report checks
- `requirements.txt`: the one dependency, Google's `phonenumbers` library
