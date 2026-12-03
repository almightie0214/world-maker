from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from world_maker import files, webbuild
from world_maker.app import create_app


@pytest.fixture
def web(tmp_path, monkeypatch):
    root = tmp_path / "web"
    root.mkdir()
    for name in ("package.json", "package-lock.json", "vite.config.ts", "tsconfig.json", "index.html"):
        (root / name).write_text(name, encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "main.tsx").write_text("first source", encoding="utf-8")
    monkeypatch.setattr(webbuild.shutil, "which", lambda name: "fake-npm" if name == "npm" else None)
    return root


class Runner:
    def __init__(self, web, *, code=0, html="new screen", missing_index=False):
        self.web = web
        self.code = code
        self.html = html
        self.missing_index = missing_index
        self.calls = []

    def __call__(self, argv, **kwargs):
        assert kwargs == {"cwd": self.web, "capture_output": True, "text": True,
                          "encoding": "utf-8", "errors": "replace"}
        assert argv[0] == "fake-npm"
        self.calls.append(argv)
        if argv[1:] == ["ci"]:
            return subprocess.CompletedProcess(argv, 0, "ci stdout\n", "ci stderr\n")
        assert argv[1:5] == ["run", "build", "--", "--outDir"]
        assert len(argv) == 7 and argv[6] == "--emptyOutDir"
        out = self.web / argv[5]
        assert out.parent == self.web / "builds" and out.name.startswith(".next-")
        out.mkdir(parents=True)
        (out / "asset.js").write_bytes(b"asset bytes")
        if not self.missing_index:
            (out / "index.html").write_text(self.html, encoding="utf-8")
        return subprocess.CompletedProcess(argv, self.code, "build stdout\n", "build stderr\n")


def seed_build(web):
    result = webbuild.ensure_web_build(web, Runner(web, html="old screen"))
    assert result.ok and result.built and result.dist
    before = {p.relative_to(result.dist): p.read_bytes() for p in result.dist.rglob("*") if p.is_file()}
    old_current = (web / "builds" / "current").read_bytes()
    (web / "src" / "main.tsx").write_text("changed source", encoding="utf-8")
    return result.dist, old_current, before


def assert_previous_unchanged(web, previous, current, before, result):
    assert not result.ok and not result.built
    assert result.dist == previous
    assert (web / "builds" / "current").read_bytes() == current
    assert {p.relative_to(previous): p.read_bytes() for p in previous.rglob("*") if p.is_file()} == before
    assert not list((web / "builds").glob(".next-*"))


def client_for(world, result):
    return TestClient(create_app(world, start_worker=False, web_build=result))


def status(client, world, role="user"):
    response = client.get("/ui-build", headers={"Authorization": f"Bearer {world.config.token(role)}"})
    assert response.status_code == 200
    return response.json()


def test_same_sources_skip_build(web):
    runner = Runner(web)
    first = webbuild.ensure_web_build(web, runner)
    assert first.ok and first.built
    runner.calls.clear()
    # 출력·기록·의존성 파일은 소스 지문에 들어가지 않는다.
    (web / "build.log").write_text("changed log", encoding="utf-8")
    (web / "node_modules" / "other").write_text("not a source", encoding="utf-8")
    result = webbuild.ensure_web_build(web, runner)
    assert result.ok and not result.built and result.dist == first.dist
    assert runner.calls == []


def test_lock_change_runs_ci_first(web):
    seed_build(web)
    (web / "package-lock.json").write_text("changed lock", encoding="utf-8")
    runner = Runner(web)
    result = webbuild.ensure_web_build(web, runner)
    assert result.ok and result.built
    assert [call[1] for call in runner.calls] == ["ci", "run"]
    assert (web / "node_modules" / ".wm-lock-sha256").read_text().strip() == hashlib.sha256(b"changed lock").hexdigest()
    assert "ci stdout" in result.log.read_text(encoding="utf-8")
    assert "ci stderr" in result.log.read_text(encoding="utf-8")


def test_failed_build_keeps_previous_build(web, world):
    previous, current, before = seed_build(web)
    runner = Runner(web, code=7)
    result = webbuild.ensure_web_build(web, runner)
    assert [call[1] for call in runner.calls] == ["run"]
    assert_previous_unchanged(web, previous, current, before, result)
    assert "build" in result.error and "exit 7" in result.error
    text = result.log.read_text(encoding="utf-8")
    assert "build stdout" in text and "build stderr" in text and result.error in text
    with client_for(world, result) as client:
        assert client.get("/").text == "old screen"
        assert client.get("/ui/asset.js").content == b"asset bytes"
        assert status(client, world) == {"ok": False, "built": False, "error": result.error, "log": str(result.log)}


@pytest.mark.parametrize("stage", ["rename", "replace", "atomic_write"])
@pytest.mark.parametrize("interrupted", [False, True])
def test_publish_failure_keeps_previous_build(web, world, monkeypatch, stage, interrupted):
    previous, current, before = seed_build(web)
    error = KeyboardInterrupt("interrupted publish") if interrupted else OSError("publish disk failure")
    reached = []

    if stage == "rename":
        real = Path.rename

        def fail_rename(path, target):
            if path.name.startswith(".next-"):
                assert (path / "index.html").is_file()
                reached.append(True)
                raise error
            return real(path, target)
        monkeypatch.setattr(Path, "rename", fail_rename)
    elif stage == "replace":
        real = files.os.replace

        def fail_replace(src, dst):
            if Path(dst) == web / "builds" / "current":
                assert Path(src).is_file()
                reached.append(True)
                raise error
            return real(src, dst)
        monkeypatch.setattr(files.os, "replace", fail_replace)
    else:
        def fail_write(path, payload):
            assert path == web / "builds" / "current"
            assert (web / "builds" / payload.decode().strip() / "index.html").is_file()
            reached.append(True)
            raise error
        monkeypatch.setattr(webbuild, "atomic_write", fail_write)

    result = webbuild.ensure_web_build(web, Runner(web))
    assert reached == [True]
    assert_previous_unchanged(web, previous, current, before, result)
    with client_for(world, result) as client:
        assert client.get("/").text == "old screen"
        assert status(client, world)["ok"] is False


def test_interrupted_publish_recovers(web, world):
    previous, current, before = seed_build(web)
    builds = web / "builds"
    (builds / ".next-x").mkdir()
    (builds / ".next-x" / "partial").write_bytes(b"partial")
    abandoned = builds / ("f" * 64)
    assert abandoned != previous
    abandoned.mkdir()
    (abandoned / "index.html").write_text("must not serve", encoding="utf-8")
    result = webbuild.ensure_web_build(web, Runner(web, code=1))
    assert_previous_unchanged(web, previous, current, before, result)
    assert not (builds / ".next-x").exists() and not abandoned.exists()
    with client_for(world, result) as client:
        assert client.get("/").text == "old screen"


def test_no_npm_reports_failure(web, world, monkeypatch):
    monkeypatch.setattr(webbuild.shutil, "which", lambda _: None)
    runner = Runner(web)
    result = webbuild.ensure_web_build(web, runner)
    assert not result.ok and result.dist is None and runner.calls == []
    assert "npm 없음" in result.error
    assert "npm 없음" in result.log.read_text(encoding="utf-8")
    with client_for(world, result) as client:
        assert client.get("/").status_code == 200
        assert status(client, world)["ok"] is False
        assert client.get("/me", headers={"Authorization": f"Bearer {world.config.token('user')}"}).status_code == 200


def test_no_build_serves_notice(web, world):
    # 완성 폴더가 있어도 current가 없으면 그 화면을 대신 내보내지 않는다.
    orphan = web / "builds" / ("a" * 64)
    orphan.mkdir(parents=True)
    (orphan / "index.html").write_text("orphan", encoding="utf-8")
    result = webbuild.ensure_web_build(web, Runner(web, code=1))
    assert result.dist is None
    with client_for(world, result) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert result.error in response.text
        assert str(result.log) in response.text
        assert "npm ci" in response.text and "npm run build" in response.text
        assert "orphan" not in response.text
        assert client.get("/me", headers={"Authorization": f"Bearer {world.config.token('user')}"}).status_code == 200


def test_success_switches_current(web, world):
    previous, current, _ = seed_build(web)
    result = webbuild.ensure_web_build(web, Runner(web))
    assert result.ok and result.built and result.error is None
    assert result.dist != previous and not previous.exists()
    assert (web / "builds" / "current").read_bytes() != current
    assert (web / "builds" / "current").read_text().strip() == result.dist.name
    assert not list((web / "builds").glob(".next-*"))
    with client_for(world, result) as client:
        assert client.get("/").text == "new screen"
        for role in ("user", "agent", "runtime"):
            assert status(client, world, role) == {"ok": True, "built": True, "error": None, "log": str(result.log)}


def test_ui_build_requires_token(web, world):
    result = webbuild.ensure_web_build(web, Runner(web))
    with client_for(world, result) as client:
        assert client.get("/ui-build").status_code == 401
        assert client.get("/ui-build", headers={"Authorization": "Bearer invalid"}).status_code == 401


@pytest.mark.parametrize("source", ["package.json", "vite.config.ts", "tsconfig.json", "index.html", "src/main.tsx", "src/new.tsx"])
def test_source_changes_rebuild_without_ci(web, source):
    first = webbuild.ensure_web_build(web, Runner(web))
    (web / source).write_text("new content", encoding="utf-8")
    runner = Runner(web)
    result = webbuild.ensure_web_build(web, runner)
    assert result.ok and result.built and result.dist != first.dist
    assert [call[1] for call in runner.calls] == ["run"]


def test_missing_index_keeps_previous_build(web):
    previous, current, before = seed_build(web)
    result = webbuild.ensure_web_build(web, Runner(web, missing_index=True))
    assert_previous_unchanged(web, previous, current, before, result)
    assert "index.html" in result.error


def test_failed_ci_keeps_previous_build_and_lock_marker(web):
    previous, current, before = seed_build(web)
    marker = web / "node_modules" / ".wm-lock-sha256"
    old_marker = marker.read_bytes()
    (web / "package-lock.json").write_text("new lock", encoding="utf-8")
    calls = []

    def fail_ci(argv, **kwargs):
        calls.append(argv)
        assert argv == ["fake-npm", "ci"]
        return subprocess.CompletedProcess(argv, 8, "", "ci failed")

    result = webbuild.ensure_web_build(web, fail_ci)
    assert_previous_unchanged(web, previous, current, before, result)
    assert len(calls) == 1 and marker.read_bytes() == old_marker
    assert "npm ci" in result.error and "ci failed" in result.log.read_text(encoding="utf-8")


def test_cleanup_failure_is_logged_and_retried_next_start(web, monkeypatch):
    first = webbuild.ensure_web_build(web, Runner(web))
    abandoned = web / "builds" / ".next-leftover"
    abandoned.mkdir()
    real = webbuild.shutil.rmtree

    def fail_remove(path):
        if path == abandoned:
            raise OSError("cleanup denied")
        return real(path)

    monkeypatch.setattr(webbuild.shutil, "rmtree", fail_remove)
    result = webbuild.ensure_web_build(web, Runner(web))
    assert result.ok and not result.built and result.dist == first.dist
    assert "cleanup denied" in result.log.read_text(encoding="utf-8")
    monkeypatch.setattr(webbuild.shutil, "rmtree", real)
    again = webbuild.ensure_web_build(web, Runner(web))
    assert again.ok and not abandoned.exists()
