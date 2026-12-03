"""ComfyUI 와 Colab 사이드카의 가짜 구현 (httpx.MockTransport)."""

from __future__ import annotations

import hashlib
import json
import threading
from functools import wraps
from urllib.parse import parse_qs

import httpx

COMFY_URL = "http://100.64.0.9:8188"
SIDECAR_URL = "http://100.64.0.9:8189"
SIDECAR_TOKEN = "sidecar-secret"


def locked(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return call


class FakeColab:
    def __init__(self):
        self.lock = threading.RLock()
        self.alive = True
        self.gpu_requests = []
        self.gpu_proc = "comfy"
        self.fetch_requests = []
        self.fetch_count = 0
        self.fetch_errors = {}
        self.fetching = []
        self.llms = []
        self.kiln_files = {}
        # 사이드카 작업 칸: (job_id, script, {이름: 바이트}) -> ({"done": ...} | {"error": ...}, {결과 이름: 바이트})
        self.job_runner = None
        self.job_state: dict = {}
        self.job_starts: list[tuple[str, str]] = []
        self.inputs: dict[str, bytes] = {}
        self.loras: dict[str, bytes] = {}
        self.models: dict[str, bytes] = {}  # models/<dest> 전체 경로 기준
        self.outputs: dict[str, bytes] = {}  # "subfolder/filename" → bytes
        self.prompts: dict[str, dict] = {}
        self.history: dict[str, dict] = {}
        self.pending_polls: dict[str, int] = {}
        self.delay_polls = 0
        self.fail_with: str | None = None
        self.tamper_sha = False
        self.interrupted = 0
        self.deleted: list[str] = []
        self.shutdown_called = False
        self.gpu_utilization = 0
        self.save_name: tuple[str, str] | None = None  # (subfolder, filename) 강제 — 악성 응답 흉내
        self.blips = 0  # 남은 일시 장애 횟수 (system_stats 만)
        self.garbage: set[str] = set()  # 모양이 틀린 응답을 낼 경로 ("/queue", "/history")
        self.cli_mode = "ok"  # ok | missing | auth | garbage | stuck
        self.cli_calls = 0
        self._n = 0

    # ---------- ComfyUI ----------
    @locked
    def comfy(self, req: httpx.Request) -> httpx.Response:
        if not self.alive:
            raise httpx.ConnectError("down", request=req)
        path = req.url.path
        if path == "/system_stats" and self.blips > 0:
            self.blips -= 1
            raise httpx.ConnectError("blip", request=req)
        if path == "/system_stats":
            return httpx.Response(200, json={
                "system": {"comfyui_version": "0.3.test"},
                "devices": [{"name": "cuda:0 NVIDIA A100-SXM4-40GB", "vram_total": 42 << 30,
                             "vram_free": 40 << 30}]})
        if path == "/upload/image":
            body = req.content
            # multipart 에서 파일명과 내용을 대충 뽑는다 (테스트용)
            boundary = req.headers["content-type"].split("boundary=")[1].encode()
            for part in body.split(b"--" + boundary):
                if b'name="image"' in part:
                    head, _, data = part.partition(b"\r\n\r\n")
                    name = head.split(b'filename="')[1].split(b'"')[0].decode()
                    self.inputs[name] = data[:-2]
                    return httpx.Response(200, json={"name": name, "subfolder": "", "type": "input"})
            return httpx.Response(400, text="no image")
        if path == "/prompt":
            data = json.loads(req.content)
            self._n += 1
            pid = f"p{self._n}"
            graph = data["prompt"]
            self.prompts[pid] = graph
            self.pending_polls[pid] = self.delay_polls
            if self.fail_with:
                self.history[pid] = {"status": {"status_str": "error", "completed": False, "messages": [
                    ["execution_error", {"exception_message": self.fail_with}]]}, "outputs": {}}
                return httpx.Response(200, json={"prompt_id": pid, "number": self._n, "node_errors": {}})
            outs = {}
            for nid, node in graph.items():
                if node["class_type"] == "SaveVideo":  # 코어 SaveVideo는 결과를 gifs 키로 낸다
                    prefix = node["inputs"]["filename_prefix"]
                    sub, _, base = prefix.rpartition("/")
                    fname = f"{base}_{self._n:05d}_.mp4"
                    self.outputs[f"{sub}/{fname}" if sub else fname] = (
                        b"\x00\x00\x00\x18ftypmp42" + hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).digest())
                    outs[nid] = {"gifs": [{"filename": fname, "subfolder": sub, "type": "output"}]}
                if node["class_type"] == "SaveImage":
                    prefix = node["inputs"]["filename_prefix"]
                    sub, _, base = prefix.rpartition("/")
                    fname = f"{base}_{self._n:05d}_.png"
                    if self.save_name:
                        sub, fname = self.save_name
                    self.outputs[f"{sub}/{fname}" if sub else fname] = (
                        b"\x89PNG\r\n\x1a\n" + hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).digest())
                    outs[nid] = {"images": [{"filename": fname, "subfolder": sub, "type": "output"},
                                            {"filename": "preview.png", "subfolder": "", "type": "temp"}]}
            self.history[pid] = {"status": {"status_str": "success", "completed": True, "messages": []},
                                 "outputs": outs}
            return httpx.Response(200, json={"prompt_id": pid, "number": self._n, "node_errors": {}})
        if path.startswith("/history/") and "/history" in self.garbage:
            return httpx.Response(200, json={path.rsplit("/", 1)[1]: {"outputs": {"9": {"images": "x"}}}})
        if path == "/queue" and req.method == "GET" and "/queue" in self.garbage:
            return httpx.Response(200, json={"queue_running": "garbage"})
        if path.startswith("/history/"):
            pid = path.rsplit("/", 1)[1]
            if self.pending_polls.get(pid, 0) > 0:
                self.pending_polls[pid] -= 1
                return httpx.Response(200, json={})
            body = {pid: self.history[pid]} if pid in self.history else {}
            # 실제 서버처럼 이스케이프된 JSON (lone surrogate 도 \\ud800 로 온다)
            return httpx.Response(200, content=json.dumps(body).encode(),
                                  headers={"content-type": "application/json"})
        if path.startswith("/object_info/"):
            node = path.rsplit("/", 1)[1]
            loaders = {"UNETLoader": ("unet_name", "diffusion_models/"),
                       "CheckpointLoaderSimple": ("ckpt_name", "checkpoints/"),
                       "CLIPLoader": ("clip_name", "text_encoders/"),
                       "VAELoader": ("vae_name", "vae/"),
                       "LoraLoader": ("lora_name", None)}
            if node not in loaders:
                return httpx.Response(200, json={})
            param, prefix = loaders[node]
            if prefix is None:
                opts = sorted(self.loras)
            else:
                opts = sorted(d[len(prefix):] for d in self.models if d.startswith(prefix))
            return httpx.Response(200, json={node: {"input": {"required": {param: [opts, {}]}}}})
        if path == "/queue" and req.method == "GET":
            pending = [[0, pid, {}, {}, []] for pid, n in self.pending_polls.items() if n > 0]
            return httpx.Response(200, json={"queue_running": pending[:1], "queue_pending": pending[1:]})
        if path == "/queue" and req.method == "POST":
            self.deleted += json.loads(req.content).get("delete", [])
            return httpx.Response(200, json={})
        if path == "/interrupt":
            self.interrupted += 1
            return httpx.Response(200, json={})
        if path == "/view":
            q = {k: v[0] for k, v in parse_qs(req.url.query.decode()).items()}
            key = f"{q.get('subfolder')}/{q['filename']}" if q.get("subfolder") else q["filename"]
            if key not in self.outputs:
                return httpx.Response(404)
            return httpx.Response(200, content=self.outputs[key])
        return httpx.Response(404)

    # ---------- 사이드카 ----------
    @locked
    def sidecar(self, req: httpx.Request) -> httpx.Response:
        if not self.alive:
            raise httpx.ConnectError("down", request=req)
        if req.headers.get("authorization") != f"Bearer {SIDECAR_TOKEN}":
            return httpx.Response(401, json={"error": "unauthorized"})
        path = req.url.path
        if path == "/status":
            return httpx.Response(200, json={"comfy_alive": self.alive and self.gpu_proc == "comfy",
                                             "models": sorted(self.models), "llms": self.llms,
                                             "fetching": self.fetching, "fetch_errors": self.fetch_errors,
                                             "gpu_proc": {"for": self.gpu_proc, "switching": False, "error": None},
                                             "gpu": {"name": "NVIDIA A100", "utilization": self.gpu_utilization},
                                             "kiln": self.job_state})
        if path == "/gpu":
            self.gpu_proc = json.loads(req.content)["for"]
            self.gpu_requests.append(self.gpu_proc)
            return httpx.Response(200, json={"for": self.gpu_proc})
        if path == "/files/sha256":
            q = {k: v[0] for k, v in parse_qs(req.url.query.decode()).items()}
            store = {"input": self.inputs, "output": self.outputs, "loras": self.loras,
                     "models": self.models, "kiln": self.kiln_files}[q["root"]]
            if q["name"] not in store:
                return httpx.Response(404)
            data = store[q["name"]]
            sha = hashlib.sha256(data).hexdigest()
            if self.tamper_sha and q["root"] == "output":
                sha = "0" * 64
            return httpx.Response(200, json={"sha256": sha, "bytes": len(data)})
        if path.startswith("/files/kiln/") and req.method == "PUT":
            data = req.read()
            self.kiln_files[path[len("/files/kiln/"):]] = data
            return httpx.Response(200, json={"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
        if path.startswith("/files/kiln/") and req.method == "GET":
            key = path[len("/files/kiln/"):]
            return httpx.Response(200, content=self.kiln_files[key]) if key in self.kiln_files else httpx.Response(404)
        if path == "/kiln/start":
            body = json.loads(req.content)
            job, script = body["job_id"], body.get("script", "kiln_train.py")
            self.job_starts.append((job, script))
            files = {k.split("/", 1)[1]: v for k, v in self.kiln_files.items() if k.startswith(job + "/")}
            result, produced = self.job_runner(job, script, files)
            for name, data in produced.items():
                self.kiln_files[f"{job}/{name}"] = data
            self.job_state = {"job_id": job, "running": False, "exit_code": 0, "result": result}
            return httpx.Response(202, json={"accepted": True, "job_id": job})
        if path == "/kiln/stop":
            return httpx.Response(200, json={"accepted": True})
        if path.startswith("/files/loras/") and req.method == "PUT":
            name = path.rsplit("/", 1)[1]
            data = req.read()
            self.loras[name] = data
            return httpx.Response(200, json={"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
        if path == "/models/fetch" and req.method == "POST":
            wanted = json.loads(req.content)["models"]
            self.fetch_requests.append(wanted)
            self.fetching = []
            self.fetch_errors = {}
            for m in wanted:
                if "llm" in m:
                    if m["llm"] not in self.llms:
                        self.llms.append(m["llm"])
                        self.fetch_count += 1
                elif m["dest"] not in self.models:
                    self.models[m["dest"]] = b"fetched:" + m["dest"].encode()
                    self.fetch_count += 1
            return httpx.Response(202, json={"accepted": True, "count": len(wanted)})
        if path == "/shutdown":
            self.shutdown_called = True
            self.alive = False  # 런타임 해제
            return httpx.Response(202, json={"accepted": True})
        return httpx.Response(404)

    # ---------- colab CLI (`colab usage`) ----------
    @locked
    def cli(self, argv: list[str]) -> tuple[int, str, str]:
        assert argv[1:] == ["usage"]
        self.cli_calls += 1
        if self.cli_mode == "missing":
            raise FileNotFoundError(argv[0])
        if self.cli_mode == "auth":
            return 1, "", "Error: not authenticated."
        if self.cli_mode == "garbage":
            return 0, "something new and different\n", ""
        billing = self.alive or self.cli_mode == "stuck"
        rate, active = ("1.54", 1) if billing else ("0.00", 0)
        return 0, (f"\x1b[1mCurrent balance:\x1b[0m 289.81 compute units\n"
                   f"Usage rate: {rate}/hr\nActive assignments: {active}\n"), ""

    def transport_factory(self, url: str):
        handler = self.sidecar if url.rstrip("/").endswith(":8189") else self.comfy
        return httpx.MockTransport(handler)
