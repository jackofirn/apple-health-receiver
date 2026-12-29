# Setting it up with a phone

> **The easy way is the start file:** see [Install](../README.md#install) in the README. This page covers
> manual installation in a terminal and troubleshooting. If you used the start file, skip the parts that install it.

The computer that runs the receiver has to be on when the phone sends. If it's off, the phone keeps what it hasn't sent
and tries again later.

> **Untested:** this guide was written from the documentation of the tools it names. Nobody has yet followed it with a
> real iPhone, so menu names may differ.

## 1. Install and start

1. Install [Python](https://www.python.org/downloads/) 3.10 or newer. On Windows, tick "Add python.exe to PATH".
2. Open a terminal (Windows: PowerShell) in the project folder.
3. Make a private place for its packages, and install:

   macOS and Linux:
   ```bash
   python3 -m venv .venv
   . .venv/bin/activate
   pip install .
   ```
   Windows:
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install .
   ```
4. Run `health-receiver serve` and leave that window open.
5. In a second terminal, activate `.venv` again and run `health-receiver token`. Copy the token. Treat it like a
   password.
6. Open <http://127.0.0.1:18123> and sign in with the token.
7. Optional check: `health-receiver fake-phone`, then reload the page. Remove the made-up person again with
   `health-receiver delete-all --user de000000-0000-4000-8000-000000000001`.

## 2. Let the phone reach it, safely

The receiver listens only on this computer, so the phone can't reach it yet. Keep it that way and put one of these in
front. **Never forward a port on your router to it**, and don't use a public tunnel.

### Option A: a private VPN (recommended)

[Tailscale](https://tailscale.com/) joins your own devices into a private network and gives the receiver an HTTPS
address that only they can open.

1. Install Tailscale on the computer and the iPhone, and sign in to the same account on both.
2. On the computer, run:
   ```bash
   tailscale serve --bg 18123
   ```
   The first time, it may ask you to turn on HTTPS certificates for your network. On Linux it may need `sudo`.
3. It prints an address like `https://my-computer.example.ts.net`. Open it in Safari on the phone. You should see the
   sign-in page.

Use `tailscale serve`, **not** `tailscale funnel`: Funnel puts it on the public internet. To stop, run
`tailscale serve reset` (this removes every address you set up with `serve`).

### Option B: your own HTTPS proxy

If you already run a reverse proxy with a certificate, such as [Caddy](https://caddyserver.com/), pass requests on to
`127.0.0.1:18123` and keep the original `Host` header (Caddy does that by itself):

```
health.home.example {
    reverse_proxy 127.0.0.1:18123
}
```

Let the proxy accept connections from your home network or VPN only.

### Why not plain HTTP on the home Wi-Fi?

`health-receiver serve --host 0.0.0.0` works, but the token and your health data then cross the network unencrypted, and
others on that Wi-Fi could read them. The receiver prints a warning when you do this.

## 3. Connect the app

1. Install [PulsHealth](https://github.com/PulsHealth/pulshealth) on the iPhone and allow it to read the Health data you
   want to send.
2. Add your own server in its Connections screen. **Server URL** is the address from step 2, with nothing after it (the
   app adds `/v1/batches` itself). **Token** is the one you copied.
3. Tap **Test Connection**, then save.
4. Turn on these types under raw samples: Sleep Analysis, Heart Rate, Resting Heart Rate, Heart Rate Variability,
   Workouts, and Body Mass if you want your weight.
5. Under aggregates, turn on **sum** for Steps, Walking + Running Distance, Active Energy and Flights Climbed, both per
   **1 hour** and per **1 day**, for all devices. The hours give you today's number, since the day's own total may only
   come after the day is over.
6. Leave the rest off. The receiver would drop it anyway, but what isn't sent can't leak.

## 4. Keep it running and backed up

* It stops when you close its window. To start it with the computer, use Task Scheduler (Windows), a Login Item (macOS)
  or a systemd user service (Linux) that runs `health-receiver serve` with the full path to the one in `.venv`.
* To back up, stop the receiver and copy the `.apple-health-receiver` folder from your home folder. That copy holds your
  health data and token, so keep it somewhere private.
* `health-receiver delete-all` erases the database, but not your backups or exported files. The app won't send old data
  again on its own afterwards.

## Troubleshooting

| What you see | What to do |
|---|---|
| `health-receiver: command not found` | Activate `.venv` again (step 1.3) in this terminal. |
| PowerShell says scripts are disabled | Run `Set-ExecutionPolicy -Scope Process RemoteSigned`, then activate again. |
| `address already in use` | Something else has that port: `health-receiver serve --port 18124`, and use it in step 2 too. |
| The app says 401 | The token is wrong. Copy it again; look for a missing character or a space. |
| The app can't connect | Check that the VPN is on, on both devices, and that the address opens in Safari. |
| 413 | The upload is over the limit. Send smaller batches from the app, or raise `AHR_MAX_BODY_MB`. |
| 400 | The receiver's window says which line was wrong. For the JSON format, see [FORMATS.md](FORMATS.md). |
| No sleep, only "In bed" | The Watch didn't record that night, or Sleep Analysis isn't allowed for the app. |
| Today's steps are missing | Turn on the hourly sums (step 3.5). |
| Signing in keeps failing behind a proxy | The proxy must pass on the original `Host` header. |
| Times are off by hours | The sender didn't name a time zone: set `AHR_TIMEZONE`, for example `Europe/Berlin`. |
