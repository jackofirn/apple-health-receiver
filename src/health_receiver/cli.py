"""The `health-receiver` command."""
from __future__ import annotations

import argparse
import logging
import os
import secrets
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import config, export, fakephone, puls, store
from .records import DEFAULT_USER, DEMO_USER

LOOPBACK = ("127.0.0.1", "localhost", "::1")


def _port() -> int:
    text = os.environ.get("AHR_PORT") or "18123"
    if not text.isdigit() or not 1 <= int(text) <= 65535:
        raise config.ConfigError("AHR_PORT must be a port number")
    return int(text)


def _run(cfg: config.Config, host: str, port: int) -> None:
    import uvicorn

    from .app import create_app
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # No access log: its lines hold addresses and who was looked at. Uploads log counts only.
    uvicorn.run(create_app(cfg), host=host, port=port, access_log=False, log_level="warning", server_header=False)


def serve(args) -> None:
    cfg = config.load()
    print(f"Dashboard:  http://{'127.0.0.1' if args.host in LOOPBACK else args.host}:{args.port}\n"
          f"Data:       {cfg.db}\nToken:      {config.read_token(config.data_dir()) if args.show_token else 'run `health-receiver token` to see it'}\nStop with Ctrl+C.", flush=True)
    if args.host not in LOOPBACK:
        print("WARNING: listening beyond this computer, without encryption. Your token and health data can be read by "
              "others on that network. See docs/SETUP.md for a private VPN or HTTPS, and never forward a router port "
              "to it.", file=sys.stderr, flush=True)
    _run(cfg, args.host, args.port)


def demo(args) -> None:
    with tempfile.TemporaryDirectory(prefix="health-demo-", ignore_cleanup_errors=True) as folder:
        cfg = config.Config(db=Path(folder) / "demo.db", token=secrets.token_urlsafe(32), timezone=config.local_zone(),
                            units=os.environ.get("AHR_UNITS", "metric").lower(), demo=True)
        store.create(cfg.db)
        with store.opened(cfg.db) as con:
            for body in fakephone.uploads(datetime.now(timezone.utc), cfg.timezone, 90):
                store.save(con, puls.read(puls.unpack(body, "gzip", cfg.max_unzipped), DEMO_USER, cfg.timezone))
        print(f"Demo with made-up data: http://127.0.0.1:{args.port}\nIt's deleted when you stop it (Ctrl+C).", flush=True)
        _run(cfg, "127.0.0.1", args.port)


def token(args) -> None:
    folder = config.data_dir()
    print(config.read_token(folder, rotate=args.rotate))
    if args.rotate:
        print("New token. Restart the receiver and put it in the phone app; old logins stop working.", file=sys.stderr)


def fake_phone(args) -> None:
    key = args.token or config.read_token(config.data_dir())
    total = fakephone.send(args.url, key, fakephone.uploads(datetime.now(timezone.utc), config.local_zone(), args.days))
    print(f"Sent {args.days} made-up days: {total.get('accepted', 0)} stored, {total.get('duplicates', 0)} already there.")


def export_(args) -> None:
    cfg = config.load()
    store.create(cfg.db)
    with store.opened(cfg.db) as con:
        people = [p["id"] for p in store.users(con)]
    chunks = export.stream(cfg.db, args.user or (people[0] if people else DEFAULT_USER), args.kind, args.format)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="") as f:
            f.writelines(chunks)
        print(f"Wrote {args.out}")
    else:
        sys.stdout.reconfigure(encoding="utf-8", newline="")
        sys.stdout.writelines(chunks)


def delete_all(args) -> None:
    cfg = config.load()
    if not args.yes and input(f"This erases {'that person' if args.user else 'all health data'} in {cfg.db}. "
                              "Type DELETE to go on: ").strip() != "DELETE":
        raise SystemExit("Nothing was deleted.")
    store.create(cfg.db)
    with store.opened(cfg.db) as con:
        print(f"Deleted {store.delete_all(con, args.user)} rows.")


def main(argv: list[str] | None = None) -> None:
    os.umask(0o077)                     # files this makes can be read by you only (no effect on Windows)
    config.load_env_file()
    try:
        p = argparse.ArgumentParser(prog="health-receiver", description="A private, self-hosted receiver for Apple Health data.")
        sub = p.add_subparsers(required=True, metavar="command")

        def command(name, run, text):
            c = sub.add_parser(name, help=text, description=text)
            c.set_defaults(run=run)
            return c
        c = command("demo", demo, "open the dashboard with made-up data; nothing is kept")
        c.add_argument("--port", type=int, default=_port())
        c = command("serve", serve, "run the receiver")
        c.add_argument("--host", default=os.environ.get("AHR_HOST") or "127.0.0.1")
        c.add_argument("--port", type=int, default=_port())
        c.add_argument("--show-token", action="store_true", help="print the token too")
        c = command("token", token, "show the token the phone and the dashboard need")
        c.add_argument("--rotate", action="store_true", help="make a new one")
        c = command("fake-phone", fake_phone, "send made-up data to a running receiver, as a separate demo person")
        c.add_argument("--url", default=f"http://127.0.0.1:{_port()}")
        c.add_argument("--token", help="default: this computer's own")
        c.add_argument("--days", type=int, default=30, choices=range(1, 366), metavar="1-365")
        c = command("export", export_, "write CSV or JSON")
        c.add_argument("kind", choices=export.KINDS)
        c.add_argument("--format", choices=("csv", "json"), default="csv")
        c.add_argument("--out", help="a file; default: print it")
        c.add_argument("--user", type=str.lower, help="a person's id; default: the one who uploaded last")
        c = command("delete-all", delete_all, "erase the stored health data")
        c.add_argument("--user", type=str.lower, help="only this person")
        c.add_argument("--yes", action="store_true", help="don't ask")
        args = p.parse_args(argv)
        args.run(args)
    except config.ConfigError as e:
        raise SystemExit(f"Setting problem: {e}") from None
    except KeyboardInterrupt:
        pass
