from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))

from fakes import COMFY_URL, SIDECAR_TOKEN, SIDECAR_URL, FakeColab  # noqa: E402
from world_maker.app import create_app  # noqa: E402
from world_maker.billing import ColabBilling  # noqa: E402
from world_maker.config import Config  # noqa: E402
from world_maker.core import World  # noqa: E402


@pytest.fixture
def colab():
    return FakeColab()


@pytest.fixture
def config(tmp_path, monkeypatch):
    # 개발자 셸의 실제 팩·LoKr 폴더를 테스트가 덮어쓰지 않게
    monkeypatch.delenv("WORLD_MAKER_PACKS", raising=False)
    monkeypatch.delenv("WORLD_MAKER_LORAS", raising=False)
    return Config.load(tmp_path / "home")


def make_world(config, colab) -> World:
    return World(config, transport_factory=colab.transport_factory, poll_interval=0.0,
                 stop_timeout=1.0, billing_timeout=0.3, billing_poll=0.05,
                 billing=ColabBilling(runner=colab.cli), resolver=fake_dns,
                 gpu_race=(), comfy_ws=None)  # 기존 시험은 GPU 하나로 본다. 경주는 test_mcp_race.py


DNS = {"wm-colab.tail1234.ts.net": ["100.64.0.9"], "public-funnel.ts.net": ["203.0.113.5"],
       "localhost": ["127.0.0.1"]}


def fake_dns(host: str) -> list[str]:
    return DNS.get(host, [])


@pytest.fixture
def world(config, colab):
    return make_world(config, colab)


class AllLanes:
    """테스트용: 모든 줄(lane)의 워커를 한 번씩 돌린다."""

    def __init__(self, workers):
        self.workers = workers

    def run_once(self) -> bool:
        return any([w.run_once() for w in self.workers.values()])

    @property
    def retry_after(self):
        return next(iter(self.workers.values())).retry_after

    @retry_after.setter
    def retry_after(self, v):
        for w in self.workers.values():
            w.retry_after = v


class Api:
    def __init__(self, world: World):
        self.world = world
        self.app = create_app(world, start_worker=False)
        self.client = TestClient(self.app)
        self.workers = self.app.state.workers
        self.worker = AllLanes(self.workers)
        self.tokens = {r: world.config.token(r) for r in ("user", "agent", "runtime")}

    def __call__(self, method: str, path: str, role: str = "agent", **kw):
        headers = kw.pop("headers", {})
        if role:
            headers["Authorization"] = f"Bearer {self.tokens[role]}"
        return self.client.request(method, path, headers=headers, **kw)

    def add_session(self, sidecar: bool = True, role: str = "runtime") -> dict:
        body = {"name": "wm-colab", "comfy_url": COMFY_URL, "gpu": "NVIDIA A100 L4"}
        if sidecar:
            body |= {"sidecar_url": SIDECAR_URL, "sidecar_token": SIDECAR_TOKEN}
        r = self("POST", "/sessions", role=role, json=body)
        assert r.status_code == 201, r.text
        return r.json()

    def run_all(self) -> None:
        while self.worker.run_once():
            pass


@pytest.fixture
def api(world):
    return Api(world)
