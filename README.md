# apple-health-receiver

Keep a copy of your Apple Health data on your own computer, and see it as a simple page: how you slept, your steps,
heart rate and workouts. An iPhone app sends the data; this small server stores it in one SQLite file that never
leaves your machine.

![The dashboard with made-up demo data](docs/dashboard.png)

*Made-up demo data.*

## Install

No programming needed. Works on Windows, Mac and Linux.

1. **Install Python** 3.10 or newer from [python.org/downloads](https://www.python.org/downloads/). On Windows, tick
   **Add python.exe to PATH** on the installer's first screen. On Ubuntu or Debian, run
   `sudo apt install python3 python3-venv` instead.
2. **Download this project:** [get the ZIP](https://github.com/jackofirn/apple-health-receiver/archive/refs/heads/main.zip), or press the green **Code** button at the top of this page, then **Download ZIP**.
3. **Extract the ZIP.** On Windows, right-click it and choose **Extract All**; starting it from inside the ZIP doesn't work.
4. **Start it** from the extracted folder:

   | | |
   |---|---|
   | Windows | double-click `start.bat` |
   | Mac | double-click `start.command` |
   | Linux | open a terminal in the folder and run `./start.command` |

The first start sets everything up inside the project folder, which can take a minute and needs the internet. Then it asks what you want:

```text
  1. Look around with made-up health data
  2. Receive data from my iPhone
```

Type a number and press Enter. Your browser opens by itself. Keep the black window open while you use the page.

<details>
<summary><b>It doesn't start?</b></summary>

- **Windows shows a security warning.** Check where the download came from and review the startup scripts before running them. If you are unsure, cancel.
- **"Python is not installed yet"** on Windows, though it is: run Python's installer again, choose **Modify**, and turn on
  **Add Python to environment variables**.
- **macOS blocks the launcher.** Check the source of the download and review the scripts. If you trust the code, open Terminal in the extracted folder and run `python3 start.py`.
- **"Permission denied"** on Mac or Linux: run `python3 start.py` in the folder instead.
- **No page opens:** the black window shows the address, like `http://127.0.0.1:18123/`. Type it into your browser.
- **The setup stopped halfway:** check your internet connection and start it again. For a fresh install, rename the project’s hidden `.venv` folder to `.venv-backup` and restart.

</details>

### First steps

1. Choose **2** in the menu. The black window shows a **token**, which is the password: paste it on the page to sign in.
2. The page is empty until your iPhone sends something. [Use it for real](#use-it-for-real) sets up the phone.

### Stop, update, remove

- **Stop:** close the black window. **Start again:** the same way as the first time.
- **Your data:** in the folder `.apple-health-receiver` in your home folder, so replacing the project folder doesn't touch it.
- **Update:** download the ZIP again and use the new folder instead of the old one.
- **Remove:** delete the project folder and `.apple-health-receiver` in your home folder.

## With a terminal

The same without the start file, for people who are used to it. Open a terminal in the project folder.

You need [Python](https://www.python.org/downloads/) 3.10 or newer.

```bash
python3 -m venv .venv
. .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install .
health-receiver demo
```

On Windows, type `python` instead of `python3`. Open <http://127.0.0.1:18123>. The demo deletes its data when you
stop it with Ctrl+C.

## Use it for real

```bash
health-receiver serve           # start it
health-receiver token           # in a second terminal: the password for the phone and the page
```

To connect a phone safely, follow [docs/SETUP.md](docs/SETUP.md). **Never open a port on your router for this.**

Two kinds of senders work:

* **[PulsHealth](https://github.com/PulsHealth/pulshealth)**, an open-source iPhone app that reads Apple Health in the
  background. The receiver speaks its published protocol, version 1.
* **Anything that can send JSON**, such as a script:

```bash
curl http://127.0.0.1:18123/v1/records \
  -H "Authorization: Bearer YOUR_TOKEN" -H "Content-Type: application/json" \
  -d '{"timezone": "Europe/Berlin", "records": [
        {"type": "sleep", "start": "2026-01-05T23:10", "end": "2026-01-06T06:40", "stage": "asleep"},
        {"type": "heart_rate", "start": "2026-01-06T08:00", "value": 62}]}'
```

Both formats are described in [docs/FORMATS.md](docs/FORMATS.md).

## Commands

| Command | What it does |
|---|---|
| `health-receiver demo` | the page with made-up data; keeps nothing |
| `health-receiver serve` | run the receiver |
| `health-receiver token` | show the token (`--rotate` makes a new one) |
| `health-receiver fake-phone` | send made-up days to a running receiver, as a separate "Demo" person |
| `health-receiver export sleep --out sleep.csv` | also `sleep-samples`, `daily`, `samples`, `workouts`; `--format json` |
| `health-receiver delete-all` | erase everything (the page has a button too; `--user ID` erases one person) |

## Settings

All optional. Set them as environment variables, or copy `.env.example` to `.env` in the folder you start from.

| Variable | Default | Meaning |
|---|---|---|
| `AHR_DATA_DIR` | `~/.apple-health-receiver` | where `health.db` and `token` live |
| `AHR_TOKEN` | made on first use | your own token, 24 characters or more |
| `AHR_TIMEZONE` | this computer's | used only when the sender doesn't name a time zone |
| `AHR_UNITS` | `metric` | or `imperial`, for the page; exports are always metric |
| `AHR_HOST`, `AHR_PORT` | `127.0.0.1`, `18123` | where it listens |
| `AHR_MAX_BODY_MB`, `AHR_MAX_UNZIPPED_MB` | `32`, `64` | the largest upload, as sent and unzipped |

## How sleep is worked out

Adding up sleep samples gives wrong answers, so `src/health_receiver/sleep.py` does this:

1. **One source at a time.** An Apple Watch and an iPhone often both report the same night. The one that measured sleep
   stages the longest is used. Another source is used only where it goes on for 2 hours or more beyond it, for example
   after the Watch's battery died.
2. **Each minute once.** Where one source overlaps itself, a measured stage beats "awake", which beats plain "asleep".
3. **Sleeps are separated** by more than 2 hours awake, or by 30 minutes if the next one starts in the afternoon after
   an ordinary night.
4. **The day's longest sleep is its night**, if it's at least 2 hours, and belongs to the day you woke up. So night
   shifts work too. The rest are naps.
5. **Real time is counted**, so a night with a clock change or a flight has the right length. Each end is shown on the
   clock of the place you were in.
6. **"In bed" isn't sleep.** If that is all the phone knows, the page says so and leaves the night out of averages.

Steps have the same problem. The phone's own daily or hourly totals, which already merge both devices, are used when
they're there. From raw samples, each hour takes the device that counted the most.

The same upload can arrive twice without being stored twice, and samples deleted in Apple Health are deleted here.

## Privacy and safety

* It listens only on your own computer unless you change that, and everything except a bare "I'm running" check at
  `/healthz` needs the token.
* Only sleep, steps, distance, active energy, flights, heart rate, resting heart rate, HRV, weight and workouts are
  stored. GPS routes, ECGs, medication, mood and your profile are counted and dropped.
* The log has counts only: no readings, dates or names.
* **The database isn't encrypted.** Anyone who can read your files can read it. Use disk encryption, and be careful
  where backups go.
* The token is one shared password. Everyone who has it can see every person's data on this receiver.

**This isn't medical advice or a medical device.** Don't make health decisions from it.

## Limits

* **Not tested with a real iPhone, Apple Watch or the PulsHealth app.** The tests use a fake phone and the sample
  uploads the PulsHealth project publishes with its protocol.
* The VPN and HTTPS steps in the setup guide are untested too.
* The sleep rules are sensible guesses with fixed limits, and Apple's own app may show slightly different numbers.
* If data arrives while you are still asleep, the first hours show as a nap until the rest comes in.
* Without a daily total, steps from raw samples are an estimate.
* A workout recorded by two apps shows twice.
* Reading back from the server into the app (PulsHealth's optional `stats` and `digest` features) isn't supported.

## Tests

```bash
pip install ".[test]"
python -m pytest
```

## License

[MIT](LICENSE). The sample uploads in `tests/fixtures/puls` are from PulsHealth under Apache-2.0; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Not affiliated with or endorsed by Apple or PulsHealth.
