"""워크플로 템플릿: ComfyUI API 형식 그래프 + 이름 붙은 파라미터.

템플릿 파일(workflows/*.json):

    {
      "name": "krea-txt2img",
      "description": "…",
      "params": {
        "prompt": {"node": "6", "input": "text", "type": "text", "default": ""},
        "seed":   {"node": "3", "input": "seed", "type": "int", "default": 0},
        "lokr":   {"node": "10", "input": "lora_name", "type": "lora",
                   "optional": true, "bypass_input": "model"},
        "pose":   {"node": "20", "input": "image", "type": "image"}
      },
      "graph": { …ComfyUI 'Save (API format)' 그래프… }
    }

- `optional` 파라미터가 비어 있으면 그 노드를 그래프에서 빼고, 그 노드의 출력 0 을
  참조하던 곳을 `bypass_input` 입력의 링크로 이어 붙인다 (예: LoKr 미사용 시
  LoraLoaderModelOnly 를 건너뛰고 UNET 을 바로 KSampler 에 연결).
- 제거된 노드를 가리키는 다른 파라미터(예: lokr_strength)는 무시된다.
- optional 파라미터에 `"repeat": true`를 주면 그 칸을 필요한 만큼 늘려 쓸 수 있다. 개수 상한은 없다.
  템플릿에는 한 칸만 있고, 요청 값에 `lokr_2`·`lokr_3_strength`처럼 번호 붙은 키가 오면 `for_values`가
  그 번호까지 노드를 복제해 bypass_input 으로 줄줄이 잇는다(복제본 파라미터에는 `repeat_of`).
  늘린 템플릿이 작업 계획에 고정되므로 접수·업로드·A/B·조건 기록은 늘어난 칸을 보통 칸처럼 다룬다.
- `image` 는 앱에 올린 입력 참조(`input:<sha256>`), `lora` 는 로컬 LoKr 폴더의 파일명.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from pathlib import Path

PARAM_TYPES = ("text", "int", "float", "choice", "image", "lora")


class TemplateError(ValueError):
    pass


def load_templates(directory: Path) -> dict[str, dict]:
    out = {}
    for p in sorted(directory.glob("*.json")):
        t = json.loads(p.read_text(encoding="utf-8"))
        validate_template(t, p.name)
        expand_repeats(t, {k: 2 for k, v in t["params"].items() if v.get("repeat")}, p.name)  # 복제가 되는 칸인지 미리 본다
        out[t["name"]] = t
    return out


def for_values(t: dict, keys) -> dict:
    """요청 값의 키(`lokr_3`, `lokr_3_strength` …)가 쓰는 번호까지 repeat 칸을 늘린 템플릿. 늘릴 것이 없으면 t 그대로."""
    counts = {}
    for base, spec in t["params"].items():
        if spec.get("repeat"):
            pat = re.compile(rf"{re.escape(base)}_(\d+)(?:_|$)")
            nums = [int(m.group(1)) for k in keys if isinstance(k, str) and (m := pat.match(k))]
            counts[base] = max([1, *nums])
    return expand_repeats(t, counts)


def expand_repeats(t: dict, counts: dict[str, int], where: str = "template") -> dict:
    """repeat 칸 base → 칸 수만큼 노드를 사슬로 늘린다 (모듈 설명 참고). 늘릴 것이 없으면 그대로 돌려준다."""
    if not any(n > 1 for n in counts.values()):
        return t
    t = copy.deepcopy(t)
    graph, params = t["graph"], t["params"]
    next_id = max((int(k) for k in graph if k.isdigit()), default=0) + 1
    added: dict[str, dict] = {}
    for pname, spec in list(params.items()):
        n = counts.get(pname, 1)
        if n < 2:
            continue
        if spec.get("repeat") is not True or not spec.get("optional") or spec["node"] not in graph:
            raise TemplateError(f"{where}: {pname}.repeat 는 있는 노드를 가리키는 optional 파라미터에 true로만 줍니다")
        node, bypass = spec["node"], spec["bypass_input"]
        links = [(nd, k, v) for nd in graph.values() for k, v in nd["inputs"].items()
                 if isinstance(v, list) and len(v) == 2 and str(v[0]) == node]
        if any(v[1] != 0 for _, _, v in links):
            raise TemplateError(f"{where}: {pname}.repeat 노드는 출력 0 만 쓰여야 함")
        siblings = {p: s for p, s in params.items() if s["node"] == node}
        prev, clones = node, {}
        for i in range(2, n + 1):
            nid = str(next_id)
            next_id += 1
            graph[nid] = copy.deepcopy(graph[node])
            graph[nid]["inputs"][bypass] = [prev, 0]
            for p, s in siblings.items():
                name = f"{pname}_{i}{p[len(pname):]}" if p.startswith(pname) else f"{p}_{i}"
                clones[name] = {k: v for k, v in s.items() if k != "repeat"} | {"node": nid, "repeat_of": pname}
            prev = nid
        for nd, k, _ in links:
            nd["inputs"][k] = [prev, 0]
        added[pname] = clones
    t["params"] = {k: v for p, s in params.items() for k, v in [(p, s), *added.get(p, {}).items()]}
    return t


def validate_template(t: dict, where: str = "template") -> None:
    for key in ("name", "params", "graph"):
        if key not in t:
            raise TemplateError(f"{where}: '{key}' 없음")
    for pname, spec in t["params"].items():
        if spec.get("type") not in PARAM_TYPES:
            raise TemplateError(f"{where}: {pname}.type 은 {PARAM_TYPES} 중 하나")
        if spec["node"] not in t["graph"]:
            raise TemplateError(f"{where}: {pname} 가 없는 노드 {spec['node']} 를 가리킴")
        if spec.get("optional") and not spec.get("bypass_input"):
            raise TemplateError(f"{where}: optional 파라미터 {pname} 에 bypass_input 필요")


def template_digest(t: dict) -> str:
    """실행에 영향을 주는 부분(파라미터 정의 + 그래프)의 SHA-256 — 이름·설명을 고쳐도 같다.
    작업의 conditions.template_sha256 와 GET /workflows 의 template_sha256 이 같은 함수에서 나온다."""
    return hashlib.sha256(json.dumps({"params": t["params"], "graph": t["graph"]}, sort_keys=True,
                                     ensure_ascii=False).encode()).hexdigest()


def public_view(t: dict, catalog: dict | None = None) -> dict:
    """catalog(colab/models.json)을 주면 그래프·파라미터 기본값·선택지가 가리키는 목록 파일을 `models`로 붙인다
    — 화면이 모델 파일과 버전 이름(label)을 보여 주는 근거다."""
    view = {"name": t["name"], "description": t.get("description", ""), "ui": t.get("ui", {}),
            "template_sha256": template_digest(t),
            "params": {k: {kk: vv for kk, vv in v.items() if kk not in ("node", "input")}
                       for k, v in t["params"].items()}}
    if catalog is not None:
        files = {f["dest"].split("/", 1)[-1]: f for b in catalog.values() for f in b.get("files", [])}
        used = set(_strings(t["graph"])) | set(_strings([[s.get("default"), s.get("choices")]
                                                          for s in t["params"].values()]))
        view["models"] = [{"file": n, "label": files[n].get("label")}
                          for n in sorted(used & files.keys())]
    return view


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _coerce(pname: str, spec: dict, value):
    typ = spec["type"]
    try:
        if typ in ("int", "float"):
            if isinstance(value, bool) or (isinstance(value, float) and not math.isfinite(value)):
                raise ValueError(value)
            num = int(value) if typ == "int" else float(value)
            if not math.isfinite(num):
                raise ValueError(value)
    except (TypeError, ValueError, OverflowError):
        raise TemplateError(f"{pname}: {typ} 값이 아님: {value!r}") from None
    if typ in ("int", "float"):
        # 템플릿의 min/max 로 범위를 막는다 (steps=10**9 같은 값이 GPU 시간을 무한히 쓰지 않게)
        lo, hi = spec.get("min"), spec.get("max")
        if (lo is not None and num < lo) or (hi is not None and num > hi):
            raise TemplateError(f"{pname}: {lo}~{hi} 범위여야 함: {value!r}")
        return num
    if typ == "choice" and value not in spec.get("choices", []):
        raise TemplateError(f"{pname}: {spec.get('choices')} 중 하나여야 함")
    if typ in ("text", "image", "lora", "choice"):
        if not isinstance(value, str):
            raise TemplateError(f"{pname}: 문자열이어야 함")
    return value


def resolve_values(t: dict, values: dict) -> dict:
    """기본값을 채우고 타입을 맞춘 '고정 조건' 전체. optional 이 비면 None."""
    unknown = set(values) - set(t["params"])
    if unknown:
        raise TemplateError(f"알 수 없는 파라미터: {sorted(unknown)}")
    out = {}
    for pname, spec in t["params"].items():
        v = values.get(pname, spec.get("default"))
        if v in (None, ""):
            if spec.get("optional"):
                out[pname] = None
                continue
            if v is None:
                raise TemplateError(f"필수 파라미터 없음: {pname}")
        out[pname] = _coerce(pname, spec, v)
    return out


def render(t: dict, values: dict, remote: dict | None = None) -> dict:
    """resolve_values 결과로 그래프를 만든다.

    remote: image/lora 파라미터의 원격 이름(업로드 후 ComfyUI 가 보는 이름).
    """
    remote = remote or {}
    graph = copy.deepcopy(t["graph"])
    removed: set[str] = set()
    for pname, spec in t["params"].items():
        if spec.get("optional") and values.get(pname) is None:
            node_id = spec["node"]
            link = graph[node_id]["inputs"][spec["bypass_input"]]
            del graph[node_id]
            removed.add(node_id)
            for node in graph.values():
                for k, v in node["inputs"].items():
                    if isinstance(v, list) and len(v) == 2 and str(v[0]) == node_id and v[1] == 0:
                        node["inputs"][k] = copy.deepcopy(link)
    for pname, spec in t["params"].items():
        if spec["node"] in removed or values.get(pname) is None:
            continue
        v = remote.get(pname, values[pname]) if spec["type"] in ("image", "lora") else values[pname]
        graph[spec["node"]]["inputs"][spec["input"]] = v
    for node_id, node in graph.items():
        for k, v in node["inputs"].items():
            if isinstance(v, list) and len(v) == 2 and str(v[0]) in removed:
                raise TemplateError(f"노드 {node_id}.{k} 가 제거된 노드 {v[0]} 를 참조")
    return graph
