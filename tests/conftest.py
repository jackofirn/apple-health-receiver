from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from health_receiver.app import create_app
from health_receiver.config import Config
from health_receiver.fakephone import encode

TOKEN = "test-token-that-is-long-enough"
TZ = "America/New_York"


def ms(text: str, tz: str = TZ) -> int:
    return round(datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(tz)).timestamp() * 1000)


class Receiver:
    def __init__(self, path):
        self.cfg = Config(db=path / "health.db", token=TOKEN, timezone=TZ, max_body=1 << 20, max_unzipped=2 << 20)
        self.http = TestClient(create_app(self.cfg), base_url="http://127.0.0.1")
        self.auth = {"Authorization": f"Bearer {TOKEN}"}

    def raw(self, body: bytes, encoding: str = "gzip", **headers):
        return self.http.post("/v1/batches", content=body, headers={**self.auth, "Content-Encoding": encoding, **headers})

    def puls(self, *lines, exported: str = "2026-01-20T12:00", **headers):
        when = datetime.fromisoformat(exported).replace(tzinfo=ZoneInfo(TZ))
        r = self.raw(encode(list(lines), when, TZ), **headers)
        assert r.status_code == 200, r.text
        return r.json()

    def simple(self, data, **headers):
        return self.http.post("/v1/records", json=data, headers={**self.auth, **headers})

    def export(self, kind: str, **params):
        r = self.http.get(f"/export/{kind}.json", params=params, headers=self.auth)
        assert r.status_code == 200, r.text
        return json.loads(r.text)

    def login(self):
        r = self.http.post("/login", content=f"token={TOKEN}", follow_redirects=False)
        assert r.status_code == 303
        return r


@pytest.fixture()
def rx(tmp_path):
    return Receiver(tmp_path)
