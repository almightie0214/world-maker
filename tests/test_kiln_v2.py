"""Kiln v2 contracts, with only GPU/model/transport boundaries replaced."""
import ast
import copy
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import Api, make_world
from test_kiln_bake import baked, execute, failed_round, run_dir, submit_bake
from test_kiln_core import EVAL, GROUPS, MODEL, VERSION, check
from test_kiln_core import payload as core_payload
from test_kiln_train import ROOT, SETTINGS, Backend, job, read, script, uploaded_adapter
from test_packs import detail, write
from world_maker.core import JobError
from world_maker.kiln import benchmark, dpo, export, forgetting, judge, profile, report, scoring
from world_maker.kinds import kiln


def digest(raw):
    return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


@pytest.mark.parametrize("method", ["sft", "dpo", "orpo"])
def test_all_model_profiles(method):
    before = profile.load()
    for model in before["models"]:
        _, _, settings = profile.resolve(model, "L4", resume=True, method=method)
        assert settings["epochs"] == (4 if method == "sft" else 3)
        assert settings["lr"] == (2e-4 if method == "sft" else 5e-5)
        assert settings["val_ratio"] == .1 and settings["early_stopping_patience"] == 2
        assert ("response_only" in settings) is (method == "sft")
        assert settings.get("beta") == (None if method == "sft" else .1)
        assert settings["adapter_dtype"] == "bf16"
        assert not any(k.startswith("dpo_") or k == "resume_epochs" for k in settings)
    assert profile.load() == before


@pytest.mark.parametrize("bad", ["", "SFT", "invalid", None, [], True])
def test_profile_invalid_method(bad):
    with pytest.raises(ValueError):
        profile.resolve(None, None, method=bad)


def test_split_deterministic_stratified_and_nonmutating(script):
    rows = [{"id": i, "format": "a" if i < 15 else "b"} for i in range(30)]
    before = copy.deepcopy(rows)
    train, val = script.split_rows(rows, .2)
    assert (train, val) == script.split_rows(rows, .2)
    assert rows == before and len(val) == 6 and len(train) == 24
    assert {r["format"] for r in val} == {"a", "b"}
    assert {r["id"] for r in train}.isdisjoint(r["id"] for r in val)
    assert sorted(r["id"] for r in train + val) == list(range(30))
    assert script.split_rows(rows[:9], .2) == (rows[:9], [])
    assert script.split_rows(rows, 0) == (rows, [])
    unique = [{"format": str(i)} for i in range(10)]
    assert tuple(map(len, script.split_rows(unique, .1))) == (9, 1)


@pytest.mark.parametrize("ratio", [-.1, 1, 2, float("nan"), float("inf")])
def test_split_rejects_invalid_ratio(script, ratio):
    with pytest.raises(ValueError):
        script.split_rows([{}] * 20, ratio)


def test_history_and_telemetry(script):
    history = [{"step": 1, "epoch": .5, "loss": 2},
               {"step": 2, "epoch": 1, "eval_loss": .8},
               {"step": 4, "epoch": 2, "eval_loss": .5},
               {"step": 6, "epoch": 3, "eval_loss": .7, "rewards/margins": .123456},
               {"train_runtime": 10}]
    metrics = script._extract_history_metrics(history)
    assert metrics == {"loss_first": 2, "loss_last": 2, "eval_loss_first": .8,
                       "eval_loss_best": .5, "eval_loss_last": .7, "best_epoch": 2,
                       "reward_margin_last": .12346,
                       "loss_curve": [{"step": 1, "epoch": .5, "loss": 2},
                                      {"step": 2, "epoch": 1, "eval_loss": .8},
                                      {"step": 4, "epoch": 2, "eval_loss": .5},
                                      {"step": 6, "epoch": 3, "eval_loss": .7, "reward_margin": .12346}]}
    assert script._extract_history_metrics([]) == {"loss_first": None, "loss_last": None}
    assert script._summarize_telemetry([]) is None
    stats = script._summarize_telemetry([
        {"base_input_tokens": 100, "adpt_input_tokens": 20, "base_ms": 10, "adpt_ms": 5,
         "base_output_tokens": 8, "adpt_output_tokens": 10},
        {"base_input_tokens": 200, "adpt_input_tokens": 40, "base_ms": 30, "adpt_ms": 15}])
    assert stats == {"base_avg_input_tokens": 150, "adpt_avg_input_tokens": 30,
                     "input_token_reduction_pct": 80, "base_avg_latency_ms": 20,
                     "adpt_avg_latency_ms": 10, "base_avg_output_tokens": 8, "adpt_avg_output_tokens": 10}
    assert script._summarize_telemetry([{"base_input_tokens": 0, "adpt_input_tokens": 0}])["input_token_reduction_pct"] is None


@pytest.fixture
def ml(script, monkeypatch):
    calls = []

    class Trainer:
        def __init__(self, **kw):
            self.kw = kw
            calls.append(("trainer", kw))
            self.state = SimpleNamespace(log_history=[{"loss": 1}, {"epoch": 1, "eval_loss": .5}])

        def train(self):
            calls.append(("train",))

    monkeypatch.setitem(sys.modules, "datasets", SimpleNamespace(Dataset=SimpleNamespace(from_list=lambda rows: rows)))
    monkeypatch.setitem(sys.modules, "trl", SimpleNamespace(**{
        name + suffix: (Trainer if suffix == "Trainer" else lambda **kw: kw)
        for name in ("SFT", "DPO", "ORPO") for suffix in ("Trainer", "Config")}))
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        EarlyStoppingCallback=lambda **kw: {"early_stop": kw}))
    monkeypatch.setitem(sys.modules, "unsloth", SimpleNamespace(PatchDPOTrainer=lambda: calls.append(("patch",))))

    def mask(trainer, **kw):
        calls.append(("mask", kw))
        return trainer

    monkeypatch.setitem(sys.modules, "unsloth.chat_templates", SimpleNamespace(train_on_responses_only=mask))
    backend = script.UnslothBackend()
    backend.model = object()
    backend.tokenizer = SimpleNamespace(apply_chat_template=lambda messages, **kw: json.dumps(messages))
    backend.fast = SimpleNamespace(for_inference=lambda model: calls.append(("inference", model)))
    monkeypatch.setattr(backend, "_prepare_peft", lambda settings, adapter: calls.append(("prepare", adapter)))
    return backend, calls


@pytest.mark.parametrize("method", ["sft", "dpo", "orpo"])
@pytest.mark.parametrize("has_val", [False, True])
def test_trainers_validation_and_response_masking(ml, method, has_val, tmp_path):
    backend, calls = ml
    settings = profile.resolve(None, None, method=method)[2]
    row = {"messages": [{"role": "user", "content": "Q"}, {"role": "assistant", "content": "A"}]} if method == "sft" else {
        "prompt": "Q", "chosen": "A", "rejected": "B"}
    kwargs = {"adapter_dir": tmp_path / "adapter", "val_rows": [row] if has_val else []}
    if method == "sft":
        metrics = backend.train([row], settings, tmp_path, **kwargs)
    else:
        metrics = backend.train_preference([row], settings, tmp_path, method=method, **kwargs)
    trainer = next(c[1] for c in calls if c[0] == "trainer")
    args = trainer["args"]
    assert ("eval_dataset" in trainer) is has_val
    assert args["save_strategy"] == ("epoch" if has_val else "no")
    if has_val:
        assert args["eval_strategy"] == "epoch" and args["load_best_model_at_end"] is True
        assert args["metric_for_best_model"] == "eval_loss" and args["greater_is_better"] is False
        assert trainer["callbacks"] == [{"early_stop": {"early_stopping_patience": 2}}]
    else:
        assert "callbacks" not in trainer and "load_best_model_at_end" not in args
    if method == "sft":
        assert ("mask", {"instruction_part": "<|im_start|>user\n", "response_part": "<|im_start|>assistant\n"}) in calls
    else:
        assert not any(c[0] == "mask" for c in calls)
        assert args["beta"] == .1 and args["max_length"] == 512 and args["max_prompt_length"] == 256
        assert trainer["train_dataset"][0]["chosen"] == "A"
        assert ("ref_model" in trainer) is (method == "dpo")
    assert metrics["eval_loss_best"] == .5
    assert calls[-2:] == [("train",), ("inference", backend.model)]


def test_required_masking_cannot_silently_disappear(ml, monkeypatch, tmp_path):
    backend, calls = ml
    monkeypatch.setitem(sys.modules, "unsloth.chat_templates", None)
    with pytest.raises(ImportError):
        backend.train([{"messages": []}], {**SETTINGS, "response_only": True}, tmp_path)
    assert ("train",) not in calls


@pytest.mark.parametrize("method", ["sft", "dpo", "orpo"])
@pytest.mark.parametrize("thinking_supported", [True, False])
def test_training_and_inference_share_non_thinking_template(ml, monkeypatch, tmp_path, method, thinking_supported):
    from contextlib import nullcontext
    backend, calls = ml
    rendered = []
    messages = [{"role": "user", "content": "Q"}]

    class Inputs(dict):
        def to(self, device):
            return self

    class Tokenizer:
        def apply_chat_template(self, messages, **kw):
            if not thinking_supported and "enable_thinking" in kw:
                raise TypeError("legacy tokenizer")
            rendered.append(kw)
            assert kw == {"tokenize": False, "add_generation_prompt": kw["add_generation_prompt"],
                          **({"enable_thinking": False} if thinking_supported else {})}
            return "Q<assistant><think></think>" if kw["add_generation_prompt"] else "Q<assistant><think></think>A"

        def __call__(self, text, **kw):
            assert text == "Q<assistant><think></think>"
            return Inputs(input_ids=SimpleNamespace(shape=(1, 3)))

        def decode(self, *args, **kw):
            return "A"

    backend.tokenizer = Tokenizer()
    backend.model = SimpleNamespace(device="cpu", generate=lambda **kw: [[1, 2, 3, 4]])
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(inference_mode=nullcontext))
    assert backend.answer_stats(messages)["text"] == "A"
    settings = profile.resolve(None, None, method=method)[2]
    if method == "sft":
        row = {"messages": messages + [{"role": "assistant", "content": "A"}]}
        backend.train([row], settings, tmp_path, val_rows=[row])
        expected = {"text": "Q<assistant><think></think>A"}
    else:
        row = {"prompt": "Q", "chosen": "A", "rejected": "B"}
        backend.train_preference([row], settings, tmp_path, method=method, val_rows=[row])
        expected = {"prompt": "Q<assistant><think></think>", "chosen": "A", "rejected": "B"}
    trainer = next(c[1] for c in calls if c[0] == "trainer")
    assert trainer["train_dataset"] == trainer["eval_dataset"] == [expected]
    assert [kw["add_generation_prompt"] for kw in rendered] == [True, method != "sft", method != "sft"]


def test_orpo_resolves_experimental_trl_namespace(ml, monkeypatch, tmp_path):
    backend, calls = ml
    seen = []

    class ExpORPOTrainer:
        def __init__(self, **kw):
            seen.append(kw)
            self.state = SimpleNamespace(log_history=[{"loss": 0.9}])

        def train(self):
            calls.append(("exp_orpo_train",))

    monkeypatch.setitem(sys.modules, "trl", SimpleNamespace(SFTTrainer=object, SFTConfig=object))
    monkeypatch.setitem(sys.modules, "trl.experimental", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "trl.experimental.orpo",
                        SimpleNamespace(ORPOConfig=lambda **kw: {"exp_cfg": kw}, ORPOTrainer=ExpORPOTrainer))
    settings = profile.resolve(None, None, method="orpo")[2]
    row = {"prompt": "Q", "chosen": "A", "rejected": "B"}
    metrics = backend.train_preference([row], settings, tmp_path, method="orpo")
    assert ("exp_orpo_train",) in calls
    assert seen and seen[0]["args"]["exp_cfg"]["beta"] == 0.1
    assert metrics["loss_last"] == 0.9


@pytest.mark.parametrize("method", ["sft", "dpo", "orpo"])
def test_runtime_v2_results(script, job, method):
    class StatsBackend(Backend):
        def answer_stats(self, messages):
            return {"text": self.answer(messages), "input_tokens": 20 if self.trained else 100,
                    "output_tokens": 8, "latency_ms": 5 if self.trained else 10}

        def train(self, rows, settings, work_dir, adapter_dir=None, val_rows=None):
            assert len(rows) == 18 and len(val_rows) == 2
            super().train(rows, settings, work_dir, adapter_dir)
            return {"loss_first": 1, "loss_last": .2, "eval_loss_best": .3, "best_epoch": 1,
                    "loss_curve": [{"epoch": 1, "eval_loss": .3}]}

        def train_preference(self, rows, settings, work_dir, adapter_dir=None, method=None, val_rows=None):
            assert method == job["method"]
            return self.train(rows, settings, work_dir, adapter_dir, val_rows)

    job.update(method=method, forgetting=forgetting.default_probes(), preference_version="prefs")
    job["forgetting_sha256"] = scoring.probes_sha256(job["forgetting"])
    job["train"]["val_ratio"] = .1
    job["train_rows"] *= 20
    job["preference_rows"] = [{"prompt": str(i), "chosen": "yes", "rejected": "no"} for i in range(20)]
    script.run(job, StatsBackend(job["out"]), job["out"])
    assert not (Path(job["out"]) / "error.json").exists()
    result = read(job["out"], "results.json")
    header = result["kiln_run"]
    assert header["method"] == method and header["train_count"] == 18 and header["val_count"] == 2
    assert header["eval_loss_best"] == .3 and header["best_epoch"] == 1
    assert header["telemetry"]["input_token_reduction_pct"] == 80
    assert ("preference_version" in header) is (method != "sft")
    from world_maker.kiln.verify import verify
    verified = verify(result, eval_items=job["eval"], groups=job["groups"], model=job["model"],
                      dataset_version=job["dataset_version"], previous=[], forgetting_probes=job["forgetting"])
    assert verified["problems"] == [] and len(verified["forgetting"]) == 8


@pytest.mark.parametrize("answer,check_spec,score", [
    ('```json\n{"a": 0, "b": false}\n```', {"kind": "json_keys", "keys": ["a", "b"]}, 1),
    ('{"a":"x"}', {"kind": "json_keys", "keys": ["a", "b"]}, .5),
    ('not json', {"kind": "json_keys", "keys": ["a"]}, 0),
    ('[]', {"kind": "json_keys", "keys": ["a"]}, 0),
    ('- a\n- b', {"kind": "exact_lines", "count": 2, "prefix": "- "}, 1),
    ('- a\nb', {"kind": "exact_lines", "count": 2, "prefix": "- "}, 0),
    ('- a', {"kind": "exact_lines", "count": 2}, 0),
    ('PostgreSQL : 5432', {"kind": "contains_all", "terms": ["postgresql", "5432"]}, 1),
    ('PostgreSQL', {"kind": "contains_all", "terms": ["postgresql", "5432"]}, .5),
    ('safe enough', {"kind": "excludes_any", "forbidden": ["BAD"], "min_chars": 8}, 1),
    ('a BAD phrase', {"kind": "excludes_any", "forbidden": ["bad"]}, 0),
    ('', {"kind": "excludes_any", "forbidden": []}, 0),
])
def test_probe_graders(answer, check_spec, score):
    assert scoring.grade_probe(answer, check_spec) == score


@pytest.mark.parametrize("answer,score", [("88", 1), ("Answer: 88.", 1), ("-88", 0),
                                          ("88.5", 0), ("0.88", 0), ("188", 0), ("88e3", 0),
                                          ("88,000", 0), ("1,088", 0)])
def test_exact_number_token(answer, score):
    assert scoring.grade_probe(answer, {"kind": "exact_number", "value": "88"}) == score


def test_probes_are_independent_and_hashed():
    probes = forgetting.default_probes()
    assert len(probes) == len({p["id"] for p in probes}) == 8
    original_hash = scoring.probes_sha256(probes)
    assert original_hash == scoring.probes_sha256([{k: p[k] for k in reversed(p)} for p in probes])
    probes[0]["check"]["keys"].append("changed")
    assert scoring.probes_sha256(probes) != original_hash
    assert scoring.probes_sha256(forgetting.default_probes()) == original_hash


@pytest.mark.parametrize("adapter,passed", [(.701, True), (.7, True), (.699, False)])
def test_forgetting_threshold(adapter, passed):
    summary = scoring.forgetting_summary([{"base_score": .8, "adpt_score": adapter}])
    assert summary["pass"] is passed
    assert summary["delta"] == round(adapter - .8, 3)
    assert scoring.forgetting_summary([]) is None
    assert scoring.forgetting_summary([{"base_score": 0, "adpt_score": 0}])["retention"] is None


def forgetting_payload():
    data = core_payload()
    probes = forgetting.default_probes()
    data["forgetting"] = [{**p, "base_ans": "88", "adpt_ans": "88",
                           "base_score": scoring.grade_probe("88", p["check"]),
                           "adpt_score": scoring.grade_probe("88", p["check"])} for p in probes]
    data["kiln_run"]["forgetting_sha256"] = scoring.probes_sha256(probes)
    return data, probes


@pytest.mark.parametrize("tamper", [None, "hash", "score", "prompt", "check", "missing", "extra", "duplicate", "answer", "shape"])
def test_forgetting_verification(tamper):
    data, probes = forgetting_payload()
    if tamper == "hash":
        data["kiln_run"]["forgetting_sha256"] = "bad"
    elif tamper in ("score", "prompt", "check", "answer"):
        key = {"score": "adpt_score", "answer": "adpt_ans"}.get(tamper, tamper)
        data["forgetting"][0][key] = None
    elif tamper == "missing":
        data["forgetting"].pop()
    elif tamper == "extra":
        data["forgetting"].append({**data["forgetting"][0], "id": "unknown"})
    elif tamper == "duplicate":
        data["forgetting"].append(data["forgetting"][0])
    elif tamper == "shape":
        data["forgetting"] = {}
    before = copy.deepcopy(data)
    from world_maker.kiln.verify import verify
    result = verify(data, eval_items=EVAL, groups=GROUPS, dataset_version=VERSION,
                    model=MODEL, previous=[], forgetting_probes=probes)
    assert bool(result["problems"]) is (tamper is not None)
    assert data == before
    if tamper is None:
        assert result["forgetting"] == data["forgetting"]
    assert "forgetting" not in check(core_payload())


@pytest.mark.parametrize("bad", [None, [], {}, {"kind": "unknown"}, {"kind": "exact_lines", "count": "x"}])
def test_untrusted_forgetting_checks_report_problems(bad):
    data = core_payload()
    data["forgetting"] = [{"id": "bad", "check": bad, "base_ans": "x", "adpt_ans": "x"}]
    assert check(data)["problems"]


def test_preferences_mining_validation_deduplication(tmp_path):
    items = [dict(id="fact", question="q", base_ans="lighthouse", adpt_ans="unknown", checklist=["lighthouse"]),
             dict(id="cjk", question="q2", base_ans="safe", adpt_ans="safe 漢", checklist=[]),
             dict(id="same", question="q3", base_ans="same", adpt_ans="same", checklist=[]),
             dict(id="better", question="q4", base_ans="unknown", adpt_ans="lighthouse", checklist=["lighthouse"])]
    mined = dpo.mine_from_results({"items": items}, {})
    assert [p["eval_id"] for p in mined] == ["fact", "cjk"]
    folder = tmp_path / "dataset"
    folder.mkdir()
    manual = {"prompt": " manual ", "chosen": " yes ", "rejected": " no "}
    path = folder / "dpo.jsonl"
    path.write_text("\n" + json.dumps(mined[0]) + "\n" + json.dumps(manual), encoding="utf-8")
    prefs, errors = dpo.build_preferences(tmp_path, previous_results={"items": items})
    assert not errors and prefs["counts"] == {"mined": 2, "manual": 1, "total": 3}
    assert prefs["version"] == hashlib.sha256(prefs["jsonl"]).hexdigest()[:12]
    assert prefs == dpo.build_preferences(tmp_path, previous_results={"items": items})[0]
    assert prefs["rows"][-1] == {"prompt": "manual", "chosen": "yes", "rejected": "no", "source": "pack_dpo"}
    path.write_text(json.dumps({**manual, "chosen": "new"}), encoding="utf-8")
    assert dpo.build_preferences(tmp_path)[0]["version"] != prefs["version"]


@pytest.mark.parametrize("raw", [b"no json", b"[]", b'{"prompt":1}',
                                  b'{"prompt":"q","chosen":"same","rejected":" same "}', b"\xff"])
def test_invalid_manual_preferences(tmp_path, raw):
    (tmp_path / "dataset").mkdir()
    (tmp_path / "dataset/dpo.jsonl").write_bytes(raw)
    prefs, errors = dpo.build_preferences(tmp_path)
    assert errors and prefs["rows"] == []


def test_no_preference_pairs(tmp_path):
    assert dpo.build_preferences(tmp_path)[1]


def judge_json(winner="A"):
    return json.dumps({"a": dict.fromkeys(judge.AXES, 5), "b": dict.fromkeys(judge.AXES, 2),
                       "winner": winner, "rationale": "Clearer."})


@pytest.mark.parametrize("swapped", [False, True])
@pytest.mark.parametrize("winner", ["A", "B", "tie"])
def test_blind_judge_mapping(swapped, winner):
    result = judge.parse_response("```json\n" + judge_json(winner) + "\n```", swapped=swapped)
    assert result["base"]["factuality"] == (2 if swapped else 5)
    assert result["adapter"]["factuality"] == (5 if swapped else 2)
    expected = "tie" if winner == "tie" else "adapter" if (winner == "A") == swapped else "base"
    assert result["winner"] == expected
    item = {"id": "e", "type": "recall", "question": "q", "base_ans": "BASE", "adpt_ans": "ADAPTER"}
    text = judge.build_prompt("canon", item, swapped=swapped)
    assert f"## Response A\n{'ADAPTER' if swapped else 'BASE'}" in text
    assert f"## Response B\n{'BASE' if swapped else 'ADAPTER'}" in text


@pytest.mark.parametrize("change", ["json", "missing", "bool", "float", "zero", "six", "winner"])
def test_judge_rejects_invalid_response(change):
    obj = json.loads(judge_json())
    if change == "missing":
        obj.pop("a")
    elif change == "winner":
        obj["winner"] = "adapter"
    elif change != "json":
        obj["a"]["persona"] = {"bool": True, "float": 1.5, "zero": 0, "six": 6}[change]
    with pytest.raises(ValueError):
        judge.parse_response("bad" if change == "json" else json.dumps(obj), swapped=False)


def test_judge_hash_and_summary():
    orders = [judge.is_swapped("run", str(i)) for i in range(100)]
    assert orders == [judge.is_swapped("run", str(i)) for i in range(100)]
    assert set(orders) == {True, False}
    items = [judge.parse_response(judge_json(w), swapped=True) for w in ("A", "B", "tie")]
    summary = judge.summarize("test", items)["summary"]
    assert summary["adapter_wins"] == summary["base_wins"] == summary["ties"] == 1
    assert summary["adapter_win_rate_pct"] == 33.3 and summary["adapter_non_loss_pct"] == 66.7
    assert summary["rubric"]["persona"] == {"base": 2, "adapter": 5, "delta": 3}
    assert judge.summarize("test", [])["summary"]["total"] == 0


@pytest.fixture
def export_script():
    spec = importlib.util.spec_from_file_location("kiln_export_test", ROOT / "colab/kiln_export.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("filename", ["colab/kiln_train.py", "colab/kiln_export.py"])
def test_runtime_ascii_and_no_heavy_imports_at_module_scope(filename):
    raw = (ROOT / filename).read_bytes()
    assert raw.isascii()
    tree = ast.parse(raw)
    heavy = {"unsloth", "torch", "trl", "datasets", "peft", "transformers"}

    def imports_outside_methods(node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return
        if isinstance(node, ast.Import):
            assert not {n.name.split(".")[0] for n in node.names} & heavy
        if isinstance(node, ast.ImportFrom):
            assert node.module.split(".")[0] not in heavy
        for child in ast.iter_child_nodes(node):
            imports_outside_methods(child)

    imports_outside_methods(tree)


@pytest.mark.parametrize("quant", [None, *profile.QUANT_FORMATS])
def test_export_formats_and_modelfile(quant):
    resolved = export.validate_quant(quant)
    assert resolved == (quant or "q4_k_m")
    text = export.render_modelfile(f"model-{resolved}.gguf", temperature=.2, num_ctx=2048)
    assert text.startswith(f"FROM ./model-{resolved}.gguf\n")
    assert '{{- range .Messages }}' in text and '<|im_start|>assistant' in text
    assert 'PARAMETER stop "<|im_end|>"' in text
    assert "PARAMETER temperature 0.2" in text and "PARAMETER num_ctx 2048" in text


@pytest.mark.parametrize("model_id,non_thinking", [
    ("Qwen/Qwen3-8B", True), ("Qwen/Qwen3-14B", True),
    ("Qwen/Qwen3.5-9B", True),
    ("Qwen/Qwen3.5-27B", True),
    ("QWEN/QWEN3-8B", True),
    ("Qwen/Qwen2.5-7B-Instruct", False), ("Qwen/Qwen30-8B", False), (None, False),
])
def test_modelfile_matches_non_thinking_model_family(model_id, non_thinking):
    assert export._uses_qwen3_non_thinking(model_id) is non_thinking
    expected = (
        'FROM ./model.gguf\n\nTEMPLATE """{{- range .Messages }}\n'
        '<|im_start|>{{ .Role }}\n{{ .Content }}<|im_end|>\n{{- end }}\n'
        '<|im_start|>assistant\n' + ('<think>\n\n</think>\n\n' if non_thinking else '') +
        '"""\n\nPARAMETER stop "<|im_start|>"\nPARAMETER stop "<|im_end|>"\n'
        'PARAMETER temperature 0.7\nPARAMETER num_ctx 4096\n')
    assert export.render_modelfile("model.gguf", model_id=model_id) == expected


@pytest.mark.parametrize("quant", ["", "Q4_K_M", "../bad", 1, [], True])
def test_export_invalid_quant(quant):
    with pytest.raises(ValueError):
        export.validate_quant(quant)


@pytest.mark.parametrize("layout", ["returned", "old", "missing", "ambiguous"])
def test_unsloth_export_loads_adapter_and_selects_requested_quant(export_script, tmp_path, monkeypatch, layout):
    calls = []
    work = tmp_path / "work"
    output = work if layout == "old" else tmp_path / "work_gguf"
    output.mkdir()
    (output / "model.F16.gguf").write_bytes(b"intermediate" * 100)
    selected = output / "model.Q4_K_M.gguf"
    if layout != "missing":
        selected.write_bytes(b"correct quant")
    if layout == "ambiguous":
        (output / "other.Q4_K_M.gguf").write_bytes(b"other")
    tokenizer = object()

    def save(folder, tok, **kw):
        assert folder == str(work) and tok is tokenizer and kw == {"quantization_method": "q4_k_m"}
        return None if layout == "old" else {"gguf_files": [str(p) for p in output.glob("*.gguf")]}

    def load(**kw):
        calls.append(kw)
        return SimpleNamespace(save_pretrained_gguf=save), tokenizer

    monkeypatch.setitem(sys.modules, "unsloth", SimpleNamespace(FastLanguageModel=SimpleNamespace(from_pretrained=load)))
    backend = export_script.UnslothExportBackend()
    if layout in ("missing", "ambiguous"):
        with pytest.raises(RuntimeError, match="exactly one"):
            backend.export_gguf("base", tmp_path / "adapter", work, "q4_k_m", tmp_path / "dest.gguf")
    else:
        dest = backend.export_gguf("base", tmp_path / "adapter", work, "q4_k_m", tmp_path / "dest.gguf")
        assert dest.read_bytes() == b"correct quant" and not selected.exists()
    assert calls[0]["model_name"] == str(tmp_path / "adapter")


def test_collect_gguf_single_deduplicates_and_prefers_exact_quant(export_script, tmp_path):
    single = tmp_path / "model.F16.gguf"
    single.write_bytes(b"single GGUF")
    shard = tmp_path / "model.F16-00001-of-00002.gguf"
    shard.write_bytes(b"incomplete shard")
    dest = tmp_path / "dest.gguf"
    candidates = [single, str(single), single.parent / "." / single.name, shard, tmp_path / "missing.gguf", tmp_path]
    assert export_script.collect_gguf(candidates, "f16", dest) == dest
    assert dest.read_bytes() == b"single GGUF" and not single.exists()
    assert shard.exists()


@pytest.mark.parametrize("layout", ["returned", "work", "sibling"])
def test_unsloth_export_merges_sharded_gguf(export_script, tmp_path, monkeypatch, layout):
    work = tmp_path / "work"
    work.mkdir()
    output = work if layout == "work" else tmp_path / "work_gguf"
    output.mkdir(exist_ok=True)
    first = output / "model.F16-00001-of-00002.gguf"
    second = output / "model.F16-00002-of-00002.gguf"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    (output / "model.Q4_K_M.gguf").write_bytes(b"wrong quant")
    tool = work / "llama.cpp/build/bin/llama-gguf-split"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"fake executable")
    monkeypatch.setattr(export_script.shutil, "which", lambda name: None)
    monkeypatch.chdir(tmp_path)
    tokenizer = object()

    def save(folder, tok, **kw):
        assert folder == str(work) and tok is tokenizer and kw == {"quantization_method": "f16"}
        return {"gguf_files": [str(second), str(first), str(first)]} if layout == "returned" else None

    monkeypatch.setitem(sys.modules, "unsloth", SimpleNamespace(FastLanguageModel=SimpleNamespace(
        from_pretrained=lambda **kw: (SimpleNamespace(save_pretrained_gguf=save), tokenizer))))
    dest = tmp_path / "model-f16.gguf"
    calls = []

    def merge(args, *, check):
        calls.append(args)
        assert args == [str(tool), "--merge", str(first), str(dest)] and check is True
        dest.write_bytes(b"merged GGUF")

    monkeypatch.setattr(export_script.subprocess, "run", merge)
    assert export_script.UnslothExportBackend().export_gguf("base", tmp_path / "adapter", work, "f16", dest) == dest
    assert dest.read_bytes() == b"merged GGUF" and len(calls) == 1
    assert first.read_bytes() == b"first" and second.read_bytes() == b"second"


@pytest.mark.parametrize("names", [
    [], ["model.F16-00001-of-00002.gguf"],
    ["model.F16-00000-of-00002.gguf", "model.F16-00002-of-00002.gguf"],
    ["model.F16-00001-of-00001.gguf"],
    ["model.F16-00001-of-00002.gguf", "other.F16-00002-of-00002.gguf"],
    ["a/model.F16-00001-of-00002.gguf", "b/model.F16-00002-of-00002.gguf"],
    ["model.F16-00001-of-00002.gguf", "model.F16-00002-of-00003.gguf"],
    ["model.F16-1-of-2.gguf", "model.F16-01-of-2.gguf", "model.F16-2-of-2.gguf"],
    ["a.F16-1-of-2.gguf", "a.F16-2-of-2.gguf", "b.F16-1-of-2.gguf", "b.F16-2-of-2.gguf"],
    ["one.F16.gguf", "two.F16.gguf"],
])
def test_collect_gguf_rejects_incomplete_or_ambiguous_sets(export_script, tmp_path, monkeypatch, names):
    candidates = [tmp_path / name for name in names]
    for candidate in candidates:
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_bytes(b"GGUF")
    monkeypatch.setattr(export_script.subprocess, "run", lambda *a, **kw: pytest.fail("invalid shard set merged"))
    dest = tmp_path / "dest.gguf"
    with pytest.raises(RuntimeError, match="exactly one"):
        export_script.collect_gguf(candidates, "f16", dest, splitter="tool")
    assert not dest.exists() and all(p.exists() for p in candidates)


@pytest.mark.parametrize("failure", ["tool_missing", "process", "no_output", "empty_output", "stale_output"])
def test_collect_gguf_merge_failures_remove_partial(export_script, tmp_path, monkeypatch, failure):
    candidates = [tmp_path / f"model.F16-{idx:05}-of-00002.gguf" for idx in (1, 2)]
    for p in candidates:
        p.write_bytes(b"shard")
    dest = tmp_path / "dest.gguf"
    if failure == "stale_output":
        dest.write_bytes(b"previous output")
    monkeypatch.setattr(export_script, "find_gguf_split", lambda extra_roots=(): None)

    def merge(args, *, check):
        if failure == "tool_missing":
            pytest.fail("missing splitter must fail before execution")
        if failure in ("process", "empty_output"):
            dest.write_bytes(b"partial" if failure == "process" else b"")
        if failure == "process":
            raise export_script.subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(export_script.subprocess, "run", merge)
    with pytest.raises(RuntimeError, match="llama-gguf-split|GGUF merge"):
        export_script.collect_gguf(candidates, "f16", dest, splitter=None if failure == "tool_missing" else "tool")
    assert not dest.exists() and all(p.read_bytes() == b"shard" for p in candidates)


@pytest.mark.parametrize("location", ["path", "cwd", "extra", "content", "missing"])
@pytest.mark.parametrize("binary", ["llama-gguf-split", "build/bin/llama-gguf-split"])
def test_find_gguf_split_search_locations(export_script, tmp_path, monkeypatch, location, binary):
    cwd, extra = tmp_path / "cwd", tmp_path / "work"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    expected = {"path": tmp_path / "on-path", "cwd": cwd / "llama.cpp" / binary,
                "extra": extra / "llama.cpp" / binary, "content": Path("/content/llama.cpp") / binary}.get(location)
    monkeypatch.setattr(export_script.shutil, "which", lambda name: str(expected) if location == "path" else None)
    # Simulate Colab's /content on Windows without creating a root-level directory.
    monkeypatch.setattr(Path, "is_file", lambda p: p == expected)
    found = export_script.find_gguf_split((extra,))
    assert (Path(found) if found is not None else None) == expected


@pytest.mark.parametrize("failure", [None, "gpu", "unpack", "install", "export", "missing"])
def test_export_runtime_markers(export_script, tmp_path, failure):
    out = tmp_path / "out"
    out.mkdir()
    for name in ("done.json", "error.json", "export.json"):
        (out / name).write_text("old")
    (out / "model-q4_k_m.gguf").write_bytes(b"stale previous export")
    adapter = uploaded_adapter(tmp_path)
    if failure == "unpack":
        adapter["sha256"] = "0" * 64

    class ExportBackend:
        def gpu(self):
            return "T4" if failure == "gpu" else "NVIDIA A100"

        def install(self):
            if failure == "install":
                raise RuntimeError("install failed")

        def export_gguf(self, model, directory, work, quant, dest):
            assert (directory / "adapter_model.safetensors").read_bytes() == b"previous weights\x00\xff"
            if failure == "export":
                raise RuntimeError("export failed")
            if failure != "missing":
                dest.write_bytes(b"GGUF model")
            return dest

    job = {"model": "model", "gpu": "A100", "quant": "q4_k_m", "adapter": adapter, "out": str(out)}
    export_script.run(job, ExportBackend(), out)
    if failure:
        assert not (out / "done.json").exists()
        assert read(out, "error.json")["phase"] == ("export" if failure == "missing" else failure)
    else:
        assert not (out / "error.json").exists()
        done = read(out, "done.json")
        assert set(done["files"]) == {"export.json", "model-q4_k_m.gguf"}
        for name, info in done["files"].items():
            assert digest((out / name).read_bytes()) == info
        assert read(out, "export.json")["adapter_sha256"] == adapter["sha256"]


def test_drive_not_mounted_stops_export_before_unpack_or_install(export_script, tmp_path, monkeypatch):
    from world_maker.kiln import artifacts
    monkeypatch.setitem(sys.modules, "kiln_artifacts", artifacts)
    check_ready = artifacts.check_ready
    monkeypatch.setattr(artifacts, "check_ready", lambda spec: check_ready(spec, drive_root=tmp_path / "absent"))
    backend = SimpleNamespace(gpu=lambda: "A100", install=lambda: pytest.fail("GPU work before Drive check"))
    job = {"gpu": "A100", "artifact_upload": {"transport": "drive", "drive_prefix": "kiln"}}
    out = tmp_path / "out"
    export_script.run(job, backend, out)
    assert "mount Drive in the Colab notebook" in read(out, "error.json")["error"]
    assert not (out / "done.json").exists()


@pytest.fixture
def completed_run(api, baked):
    cli, _ = baked
    completed = execute(api, submit_bake(api))
    assert completed["state"] == "succeeded" and completed["result"]["verified"] is True
    return cli, completed


@pytest.mark.parametrize("method", ["dpo", "orpo"])
def test_preference_bake_round_and_input_freeze(api, baked, method):
    cli, _ = baked
    previous = failed_round(api, cli)
    pending = submit_bake(api, method=method, resume=previous["id"], forgetting=False)
    assert pending["conditions"]["method"] == method
    assert pending["conditions"]["preference_counts"]["mined"] > 0
    original = cli.result

    def result(job):
        result = original(job)
        result["kiln_run"]["preference_version"] = job["preference_version"]
        return result

    cli.result = result
    final = execute(api, pending)
    assert final["state"] == "succeeded", final["error"]
    assert final["result"]["verified"] is True and final["result"]["method"] == method
    uploaded = json.loads(cli.files[(final["id"], "job.json")])
    assert "forgetting" not in uploaded and uploaded["preference_rows"]
    assert uploaded["resume"]["sha256"] == pending["conditions"]["resume"]["adapter"]["sha256"]
    assert detail(api)["last_run"]["round"] == 2
    pending = submit_bake(api, method=method, resume=previous["id"])
    (api.world.packs.path("haneul") / "dataset/dpo.jsonl").write_text(
        json.dumps({"prompt": "new", "chosen": "yes", "rejected": "no"}), encoding="utf-8")
    cli.calls.clear()
    final = execute(api, pending)
    assert final["state"] == "failed" and "바뀌었" in final["error"] and not cli.calls


@pytest.mark.parametrize("methods", [("dpo", "dpo"), ("orpo", "orpo"), ("dpo", "orpo")])
def test_preference_runs_preserve_distinct_build_snapshots(api, baked, methods):
    cli, _ = baked
    root = api.world.packs.path("haneul")
    original_result = cli.result

    def result(job):
        payload = original_result(job)
        payload["kiln_run"]["preference_version"] = job["preference_version"]
        return payload

    cli.result = result
    builds = []
    for idx, method in enumerate(methods):
        (root / "dataset/dpo.jsonl").write_text(json.dumps({
            "prompt": "Q", "chosen": f"chosen-{idx}", "rejected": f"rejected-{idx}"}), encoding="utf-8")
        pref, errors = dpo.build_preferences(root)
        assert not errors
        pending = submit_bake(api, method=method, forgetting=False)
        final = execute(api, pending)
        assert final["state"] == "succeeded" and final["result"]["verified"] is True, final["error"]
        builds.append((pending["conditions"], pref["jsonl"]))
    first, second = [conditions for conditions, _ in builds]
    assert first["dataset_version"] == second["dataset_version"]
    assert first["preference_version"] != second["preference_version"]
    base = root / "dataset-build" / first["dataset_version"]
    assert (base / "train.jsonl").is_file() and (base / "manifest.json").is_file()
    assert not (base / "dpo.jsonl").exists()
    for conditions, jsonl in builds:
        folder = base / "preferences" / conditions["preference_version"]
        assert (folder / "dpo.jsonl").read_bytes() == jsonl
        assert json.loads((folder / "manifest.json").read_bytes()) == conditions


@pytest.mark.parametrize("field", ["method", "preference_version"])
def test_preference_result_identity_verified(api, baked, field):
    cli, _ = baked
    previous = failed_round(api, cli)
    original = cli.result

    def result(job):
        data = original(job)
        data["kiln_run"].update(method=job["method"], preference_version=job["preference_version"])
        data["kiln_run"][field] = "wrong"
        return data

    cli.result = result
    final = execute(api, submit_bake(api, method="dpo", resume=previous["id"]))
    assert final["state"] == "succeeded"
    assert final["result"]["verified"] is False and final["result"]["pass"] is None
    assert field in (run_dir(api, final) / "integrity.json").read_text("utf-8")


@pytest.mark.parametrize("params", [{"method": "bad"}, {"method": "dpo"}, {"forgetting": "true"}])
def test_bake_v2_admission_errors(api, baked, params):
    before = api.world.jobs.all()
    response = api("POST", "/jobs", json={"kind": "kiln.bake", "params": {"pack": "haneul", **params}})
    assert response.status_code == 400 and api.world.jobs.all() == before


@pytest.fixture
def judge_model(monkeypatch):
    m = {"name": "judge-test", "url": "http://test", "model": "fake"}
    monkeypatch.setattr(kiln.prompt_kind, "models", lambda world: [m])
    monkeypatch.setattr(kiln.prompt_kind, "unavailable", lambda world, model: None)
    return m


def submit_job(api, kind, run, **params):
    response = api("POST", "/jobs", json={"kind": kind, "params": {"pack": "haneul", "run": run, **params}})
    assert response.status_code == 202, response.text
    return api.world.jobs.get(response.json()["id"])


@pytest.mark.parametrize("outcome", ["success", "retry", "invalid", "cancel", "shutdown"])
def test_judge_job_persistence_and_cancellation(api, completed_run, judge_model, monkeypatch, outcome):
    _, prior = completed_run
    root = run_dir(api, prior)
    old_report = (root / "report.md").read_bytes()
    canon = api.world.packs.read("haneul", "canon.md")[0].decode("utf-8")
    write(api, "canon.md", b"edited after training")
    pending = submit_job(api, "kiln.judge", prior["id"], model=judge_model["name"])
    assert pending["conditions"]["canon"] == canon
    assert api.world.lane_of(pending) == "prompt"
    calls = []
    n_items = len(json.loads((root / "results.json").read_bytes())["items"])

    def call(ctx, model, system, user):
        assert model == judge_model and system == judge.JUDGE_SYSTEM and canon.strip() in user
        assert "edited after training" not in user
        calls.append(user)
        if len(calls) == n_items and outcome == "cancel":
            api("POST", f"/jobs/{pending['id']}/cancel")
        if len(calls) == n_items and outcome == "shutdown":
            api.world.events.close()
        return "bad JSON" if outcome == "invalid" or (outcome == "retry" and len(calls) == 1) else judge_json()

    monkeypatch.setattr(kiln.prompt_kind, "call_model", call)
    assert api.workers["prompt"].run_once()
    final = api.world.jobs.get(pending["id"])
    if outcome in ("invalid", "cancel", "shutdown"):
        assert final["state"] == ("cancelled" if outcome == "cancel" else "failed")
        assert not (root / "judge.json").exists() and (root / "report.md").read_bytes() == old_report
        if outcome == "invalid":
            assert len(calls) == 2
    else:
        assert final["state"] == "succeeded", final["error"]
        result = json.loads((root / "judge.json").read_bytes())
        assert result["summary"]["total"] == n_items
        assert len(calls) == n_items + int(outcome == "retry")
        assert "LLM-as-a-Judge" in (root / "report.md").read_text("utf-8")
        assert detail(api)["last_run"]["judge"]["model"] == judge_model["name"]
        assert final["result"]["summary"] == result["summary"]


def test_session_judge_routes_to_gpu_lane(api, completed_run, judge_model):
    judge_model["session"] = "local-model"
    pending = submit_job(api, "kiln.judge", completed_run[1]["id"], model=judge_model["name"])
    assert api.world.uses_session(pending) and api.world.lane_of(pending) == "gen"
    assert api.workers["prompt"].run_once() is False


@pytest.fixture
def export_sidecar(api, completed_run, monkeypatch):
    cli, prior = completed_run
    cli.calls.clear()

    def start(job_id, script=None):
        assert script == "kiln_export.py"
        cli.calls.append(("start_export", job_id))
        cli.exec_count += 1
        cli.job_id = job_id
        job = json.loads(cli.files[(job_id, "job.json")])
        data = b"GGUF\x00test-model"
        name = f"model-{job['quant']}.gguf"
        metadata = {"model_id": job["model"], "quant": job["quant"], "gpu": job["gpu"],
                    "adapter_sha256": job["adapter"]["sha256"], "gguf_file": name,
                    "gguf_bytes": len(data), "gguf_sha256": digest(data)["sha256"], "export_seconds": 1.5}
        files = {name: data, "export.json": json.dumps(metadata).encode()}
        cli.files.update({(job_id, name): raw for name, raw in files.items()})
        cli.done = {"files": {name: digest(raw) for name, raw in files.items()}}

    monkeypatch.setattr(cli, "kiln_start", start)
    return cli, prior


@pytest.mark.parametrize("quant", profile.QUANT_FORMATS)
def test_export_job_and_downloads(api, export_sidecar, quant):
    cli, prior = export_sidecar
    api.world.sessions.update(prior["session_id"], gpu="NVIDIA L4")
    pending = submit_job(api, "kiln.export", prior["id"], quant=quant, gpu="L4")
    assert api.world.required_gpu(pending) == "L4"
    blocked = api("POST", "/jobs", json={"kind": "kiln.bake", "params": {"pack": "haneul"}})
    assert blocked.status_code == 400
    final = execute(api, pending)
    assert final["state"] == "succeeded", final["error"]
    names = {f"model-{quant}.gguf", f"Modelfile.{quant}", f"export.{quant}.json"}
    base = f"/packs/haneul/runs/{prior['id']}"
    listing = api("GET", base + "/exports")
    assert listing.status_code == 200 and {x["name"] for x in listing.json()} == names
    for entry in listing.json():
        response = api("GET", base + "/exports/" + entry["name"])
        assert response.status_code == 200 and len(response.content) == entry["bytes"]
    assert api("GET", base + f"/exports/model-{quant}.gguf").content == b"GGUF\x00test-model"
    assert api("GET", base + "/report").status_code == 200
    adapter = api("GET", base + "/adapter")
    assert adapter.content == b"fake adapter\x00\xff"
    assert adapter.headers["x-sha256"] == digest(adapter.content)["sha256"]
    assert detail(api)["last_run"]["exports"] == [f"model-{quant}.gguf"]
    summary = api("GET", "/packs/haneul/benchmark").json()
    assert summary["count"] == 1 and summary["runs"][0]["exports"] == [f"model-{quant}.gguf"]
    assert "SFT" in summary["markdown"]


@pytest.mark.parametrize("model_id,non_thinking", [
    ("Qwen/Qwen3-8B", True), ("Qwen/Qwen3.5-27B", True),
    ("Qwen/Qwen2.5-7B-Instruct", False),
])
def test_export_modelfile_uses_job_model(api, export_sidecar, model_id, non_thinking):
    _, prior = export_sidecar
    meta_path = run_dir(api, prior) / "meta.json"
    meta = json.loads(meta_path.read_bytes())
    meta_path.write_text(json.dumps({**meta, "model": model_id}), encoding="utf-8")
    pending = submit_job(api, "kiln.export", prior["id"])
    assert pending["conditions"]["model"] == model_id
    final = execute(api, pending)
    assert final["state"] == "succeeded", final["error"]
    for url in (f"/packs/haneul/runs/{prior['id']}/exports/Modelfile.q4_k_m",
                f"/jobs/{final['id']}/outputs/Modelfile.q4_k_m"):
        response = api("GET", url)
        assert response.status_code == 200
        text = response.content.decode("utf-8")
        assert ('<|im_start|>assistant\n<think>\n\n</think>\n\n"""' in text) is non_thinking
        if not non_thinking:
            assert '<|im_start|>assistant\n"""' in text and "<think>" not in text


@pytest.mark.parametrize("kind", ["kiln.bake", "kiln.export"])
@pytest.mark.parametrize("cache", ["hit", "hash", "size", "missing", "error"])
def test_same_session_adapter_cache(api, baked, export_sidecar, monkeypatch, kind, cache):
    cli, prior = export_sidecar
    if kind == "kiln.bake":
        monkeypatch.setattr(cli, "kiln_start", type(cli).kiln_start.__get__(cli))
        prior = failed_round(api, cli)
    expected = digest(cli.files[(prior["id"], "adapter.tar")])
    calls = []

    def probe(root, name):
        calls.append((root, name))
        if cache == "error":
            raise RuntimeError("session unavailable")
        if cache == "missing":
            return None
        return {**expected, **({"sha256": "0" * 64} if cache == "hash" else {}),
                **({"bytes": expected["bytes"] + 1} if cache == "size" else {})}

    monkeypatch.setattr(cli, "file_sha256", probe, raising=False)
    cli.calls.clear()
    pending = (submit_bake(api, resume=prior["id"]) if kind == "kiln.bake"
               else submit_job(api, kind, prior["id"]))
    final = execute(api, pending)
    assert final["state"] == "succeeded", final["error"]
    assert calls == [("kiln", prior["id"] + "/adapter.tar")]
    uploaded = json.loads(cli.files[(pending["id"], "job.json")])
    field = "resume" if kind == "kiln.bake" else "adapter"
    filename = "resume.tar" if kind == "kiln.bake" else "adapter.tar"
    expected_path = (f"/content/kiln/{prior['id']}/adapter.tar" if cache == "hit"
                     else f"/content/kiln/{pending['id']}/{filename}")
    assert uploaded[field] == {"path": expected_path, **expected}
    assert ((pending["id"], filename) in cli.files) is (cache != "hit")


@pytest.mark.parametrize("kind", ["kiln.bake", "kiln.export"])
@pytest.mark.parametrize("transport", ["drive", "s3", "hf", "bogus"])
def test_transport_rejected_before_queue_without_configuration(api, export_sidecar, monkeypatch, kind, transport):
    import os
    for key in os.environ:
        if key.startswith(("WORLD_MAKER_S3_", "WORLD_MAKER_DRIVE_", "WORLD_MAKER_HF_")) or key in ("HF_TOKEN", "WORLD_MAKER_RCLONE_REMOTE"):
            monkeypatch.delenv(key)
    cli, prior = export_sidecar
    before = len(api.world.jobs.all())
    response = api("POST", "/jobs", json={"kind": kind, "params": {
        "pack": "haneul", "transport": transport, **({"run": prior["id"]} if kind == "kiln.export" else {})}})
    assert response.status_code == 400, response.text
    assert len(api.world.jobs.all()) == before and not cli.calls


@pytest.mark.parametrize("kind", ["kiln.bake", "kiln.export"])
@pytest.mark.parametrize("transport", ["drive", "s3", "hf"])
def test_external_transport_job_keeps_small_json_on_sidecar(api, export_sidecar, tmp_path, monkeypatch, kind, transport):
    import os

    import httpx
    from test_kiln_artifacts import configure, mock_http
    from world_maker.kiln import artifacts
    for key in os.environ:
        if key.startswith(("WORLD_MAKER_S3_", "WORLD_MAKER_DRIVE_", "WORLD_MAKER_HF_")) or key in ("HF_TOKEN", "WORLD_MAKER_RCLONE_REMOTE"):
            monkeypatch.delenv(key)
    cfg = configure(api.world.config.home, transport)
    # Fixture-owned settings take precedence over any developer shell credentials.
    monkeypatch.setattr(artifacts, "resolve", lambda home, chosen: cfg)
    cli, prior = export_sidecar
    if transport == "drive":
        status = cli.status
        monkeypatch.setattr(cli, "status", lambda: {**status(), "drive_mounted": True})
    control_calls = []
    real_client = httpx.Client

    def control(req):
        control_calls.append(req.method)
        assert req.method == "POST" and req.url.params["uploads"] == ""
        return httpx.Response(200, text="<Result><UploadId>export-upload</UploadId></Result>")

    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(control), **kw))
    original = cli.kiln_start if kind == "kiln.export" else type(cli).kiln_start.__get__(cli)
    staged = {}

    def start(job_id, script=None):
        if kind == "kiln.export":
            original(job_id, script=script)
        else:
            original(job_id)
        job = json.loads(cli.files[(job_id, "job.json")])
        spec = job["artifact_upload"]
        assert spec["transport"] == transport and job["job_id"] == job_id
        if transport == "s3":
            assert ("multipart" in spec) is (kind == "kiln.export")
            if kind == "kiln.export":
                assert spec["multipart"]["upload_id"] == "export-upload"
        name = "adapter.tar" if kind == "kiln.bake" else "model-q4_k_m.gguf"
        data = cli.files.pop((job_id, name))
        relative = "kiln/" + job_id + "/" + name
        location = {"drive": {"drive_path": relative}, "s3": {"object_key": relative},
                    "hf": {"repo_id": "owner/private", "repo_path": relative}}[transport]
        cli.done["files"][name].update(transport=transport, **location)
        staged[name] = data
        if transport == "drive":
            path = Path(cfg["drive_root"]) / relative
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
        if transport == "hf":
            assert cli.files[(job_id, "hf.token")] == b"test-hf-token"

    def respond(req):
        if transport == "s3":
            assert req.url.host == "objects.example" and "X-Amz-Signature" in str(req.url)
            assert "authorization" not in req.headers
        else:
            assert req.url.host == "huggingface.co" and req.headers["authorization"] == "Bearer test-hf-token"
        return httpx.Response(200, content=staged[req.url.path.rsplit("/", 1)[-1]])

    mock_http(monkeypatch, respond)
    monkeypatch.setattr(cli, "kiln_start", start)
    pending = (submit_bake(api, transport=transport) if kind == "kiln.bake"
               else submit_job(api, kind, prior["id"], transport=transport))
    assert pending["conditions"]["transport"] == transport
    final = execute(api, pending)
    assert final["state"] == "succeeded", final["error"]
    assert control_calls == (["POST"] if transport == "s3" and kind == "kiln.export" else [])
    assert [c[2] for c in cli.calls if c[0] == "download"] == ["results.json" if kind == "kiln.bake" else "export.json"]
    assert not any(value in json.dumps(final) for value in ("test-secret", "test-access", "test-hf-token", "X-Amz-Signature"))
    for root in (api.world.config.jobs_dir, api.world.config.outputs_dir, api.world.config.packs_dir):
        for path in root.rglob("*.json"):
            text = path.read_text("utf-8")
            assert not any(secret in text for secret in ("test-secret", "test-access", "test-hf-token", "X-Amz-Signature")), path


@pytest.mark.parametrize("kind", ["kiln.bake", "kiln.export"])
@pytest.mark.parametrize("failure", ["cancel", "start"])
def test_hf_token_scrubbed_when_process_never_consumes_it(api, export_sidecar, monkeypatch, kind, failure):
    cli, prior = export_sidecar
    cfg = {"transport": "hf", "repo_id": "owner/private", "prefix": "kiln", "hf_token": "artifact-secret"}
    monkeypatch.setattr(kiln.artifacts, "resolve", lambda *a: cfg)
    pending = (submit_bake(api, transport="hf") if kind == "kiln.bake"
               else submit_job(api, kind, prior["id"], transport="hf"))
    original = cli.upload_kiln

    def upload(path, job_id, name, sha256, *, check):
        result = original(path, job_id, name, sha256, check=check)
        if name == "hf.token" and path.stat().st_size and failure == "cancel":
            api("POST", f"/jobs/{job_id}/cancel")
        return result

    def start(*a, **kw):
        raise RuntimeError("start failed")

    monkeypatch.setattr(cli, "upload_kiln", upload)
    monkeypatch.setattr(cli, "kiln_start", start)
    final = execute(api, pending)
    assert final["state"] == ("cancelled" if failure == "cancel" else "failed")
    assert cli.files[(pending["id"], "hf.token")] == b""
    assert "artifact-secret" not in json.dumps(final)


@pytest.mark.parametrize("field", ["model_id", "quant", "adapter_sha256", "gguf_file", "gguf_sha256", "gguf_bytes"])
def test_export_rejects_misbound_metadata(api, export_sidecar, monkeypatch, field):
    cli, prior = export_sidecar
    start = cli.kiln_start

    def tamper(job_id, **kwargs):
        start(job_id, **kwargs)
        meta = json.loads(cli.files[(job_id, "export.json")])
        meta[field] = 999 if field == "gguf_bytes" else "wrong"
        raw = json.dumps(meta).encode()
        cli.files[(job_id, "export.json")] = raw
        cli.done["files"]["export.json"] = digest(raw)

    monkeypatch.setattr(cli, "kiln_start", tamper)
    final = execute(api, submit_job(api, "kiln.export", prior["id"]))
    assert final["state"] == "failed" and "불일치" in final["error"]
    assert not (run_dir(api, prior) / "exports").exists()
    assert cli.calls[-1] == ("stop", final["id"])


@pytest.mark.parametrize("end", ["retry", "cancel", "error"])
def test_export_recovery_and_cancellation(api, export_sidecar, monkeypatch, end):
    cli, prior = export_sidecar
    pending = submit_job(api, "kiln.export", prior["id"])
    if end == "retry":
        cli.download_failures = 1
    elif end == "error":
        cli.errors = [{"phase": "export", "error": "conversion failed"}]
    else:
        upload = cli.upload_kiln

        def cancel(*args, **kwargs):
            got = upload(*args, **kwargs)
            api("POST", f"/jobs/{pending['id']}/cancel")
            return got

        monkeypatch.setattr(cli, "upload_kiln", cancel)
    final = execute(api, pending)
    assert final["state"] == {"retry": "succeeded", "cancel": "cancelled", "error": "failed"}[end]
    if end == "cancel":
        assert not any(c[0] == "start_export" for c in cli.calls)
    if end != "retry":
        assert not (run_dir(api, prior) / "exports").exists()


@pytest.mark.parametrize("mounted", [False, None, "true", 1])
def test_drive_export_fails_before_gpu_handoff(api, export_sidecar, monkeypatch, mounted):
    cli, prior = export_sidecar
    monkeypatch.setattr(kiln.artifacts, "resolve", lambda *a: {"transport": "drive", "drive_prefix": "kiln"})
    original = cli.status
    monkeypatch.setattr(cli, "status", lambda: {**original(), **({"drive_mounted": mounted} if mounted is not None else {})})
    final = execute(api, submit_job(api, "kiln.export", prior["id"], transport="drive"))
    assert final["state"] == "failed"
    assert "drive.mount('/content/drive')" in final["error"]
    assert not any(call[0] in ("gpu", "start_export", "upload", "stop") for call in cli.calls)


@pytest.mark.parametrize("kind", ["kiln.bake", "kiln.export"])
@pytest.mark.parametrize("mounted", [True, False])
def test_drive_preflight_uses_real_sidecar_status(api, export_sidecar, monkeypatch, kind, mounted):
    import httpx
    from world_maker.remote import SidecarClient
    _, prior = export_sidecar
    requests, handoffs = [], []

    def respond(request):
        requests.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path == "/status":
            return httpx.Response(200, json={"drive_mounted": mounted})
        assert request.method == "POST" and request.url.path == "/kiln/stop"
        return httpx.Response(200, json={"stopped": True})

    client = SidecarClient("http://runtime", "token", httpx.MockTransport(respond))
    monkeypatch.setattr(api.world, "sidecar", lambda *a, **kw: client)
    monkeypatch.setattr(kiln.artifacts, "resolve", lambda *a: {"transport": "drive", "drive_prefix": "kiln"})

    def handoff(ctx, target):
        handoffs.append(target)
        raise JobError("stopped at GPU handoff boundary")

    monkeypatch.setattr(kiln, "handoff", handoff)
    pending = (submit_bake(api, transport="drive") if kind == "kiln.bake" else
               submit_job(api, kind, prior["id"], transport="drive"))
    final = execute(api, pending)
    assert final["state"] == "failed"
    if mounted:
        assert handoffs == ["kiln"] and final["error"] == "stopped at GPU handoff boundary"
        assert requests == [("GET", "/status"), ("POST", "/kiln/stop")]
    else:
        assert not handoffs and "drive.mount('/content/drive')" in final["error"]
        assert requests == [("GET", "/status")]


@pytest.mark.parametrize("failure", ["cancel", "start", "export", "cleanup"])
def test_s3_export_aborts_initiated_multipart_on_failure(api, export_sidecar, monkeypatch, failure):
    from test_kiln_artifacts import configure
    cli, prior = export_sidecar
    cfg = configure(api.world.config.home, "s3")
    monkeypatch.setattr(kiln.artifacts, "resolve", lambda *a: cfg)
    initiated, aborted = [], []

    def create(config, key):
        initiated.append(key)
        return "upload-id"

    def abort(config, key, upload_id):
        aborted.append((key, upload_id))
        assert ("stop", pending["id"]) in cli.calls
        if failure == "cleanup":
            raise RuntimeError("cleanup failed")

    monkeypatch.setattr(kiln.artifacts, "create_s3_multipart", create)
    monkeypatch.setattr(kiln.artifacts, "abort_s3_multipart", abort)
    pending = submit_job(api, "kiln.export", prior["id"], transport="s3")
    upload = cli.upload_kiln

    def cancel(*args, **kw):
        got = upload(*args, **kw)
        api("POST", f"/jobs/{pending['id']}/cancel")
        return got

    def fail_start(*args, **kw):
        raise RuntimeError("start failed")

    if failure == "cancel":
        monkeypatch.setattr(cli, "upload_kiln", cancel)
    elif failure in ("start", "cleanup"):
        monkeypatch.setattr(cli, "kiln_start", fail_start)
    else:
        cli.errors = [{"phase": "export", "error": "conversion failed"}]
    final = execute(api, pending)
    assert final["state"] == ("cancelled" if failure == "cancel" else "failed")
    key = f"kiln/{pending['id']}/model-q4_k_m.gguf"
    assert initiated == [key] and aborted == [(key, "upload-id")]
    assert "cleanup failed" not in str(final["error"])


@pytest.mark.parametrize("phase", ["export", "collect", "collected", "published"])
def test_export_restart_does_not_repeat_gpu_work(api, export_sidecar, monkeypatch, config, colab, phase):
    cli, prior = export_sidecar
    pending = submit_job(api, "kiln.export", prior["id"])
    if phase in ("collected", "published"):
        original = api.world.packs.record_export

        class Crash(BaseException):
            pass

        def crash(*args, **kwargs):
            if phase == "published":
                original(*args, **kwargs)
            raise Crash()

        monkeypatch.setattr(api.world.packs, "record_export", crash)
        with pytest.raises(Crash):
            execute(api, pending)
    else:
        api.world.jobs.update(pending["id"], state="running", runtime={"phase": phase},
                              session_id=api.world.active_sessions()[0]["id"])
    sid = api.world.jobs.get(pending["id"])["session_id"]
    api.world.sessions.update(sid, state="stopped")
    count = cli.exec_count
    cli.calls.clear()
    restored_world = make_world(config, colab)
    monkeypatch.setattr(restored_world, "sidecar", lambda session, **kw: cli)
    final = execute(Api(restored_world), pending)
    assert cli.exec_count == count
    if phase in ("collected", "published"):
        assert final["state"] == "succeeded", final["error"]
        assert cli.calls == []
    else:
        assert final["state"] == "failed" and "다시 접수" in final["error"]
        assert cli.calls == [("stop", pending["id"])]


@pytest.mark.parametrize("role,status", [(None, 401), ("runtime", 403), ("agent", 200), ("user", 200)])
def test_run_endpoints_authorization(api, completed_run, role, status):
    _, prior = completed_run
    base = f"/packs/haneul/runs/{prior['id']}"
    for route in ("/packs/haneul/benchmark", base + "/report", base + "/adapter", base + "/exports"):
        assert api("GET", route, role=role).status_code == status
    assert api("GET", base + "/exports/missing.gguf", role=role).status_code == (404 if status == 200 else status)


def test_export_paths_and_empty_benchmark(api, baked):
    assert api("GET", "/packs/haneul/benchmark").json()["count"] == 0
    for name in ("../adapter.tar", "C:bad", "bad/name", "bad\\name", "", ".hidden"):
        with pytest.raises(JobError):
            api.world.packs.run_export_file("haneul", "job_20260101000000_abcdef", name)


def test_benchmark_cli_and_optional_report_sections(api, completed_run, monkeypatch, capsys):
    from world_maker import cli, core
    _, prior = completed_run
    monkeypatch.setattr(core, "World", lambda config: api.world)
    summary = api.world.packs.benchmark("haneul")
    cli.main(["--home", str(api.world.config.home), "kiln", "benchmark", "haneul", "--json"])
    assert json.loads(capsys.readouterr().out) == summary
    cli.main(["--home", str(api.world.config.home), "kiln", "benchmark", "haneul"])
    assert capsys.readouterr().out == summary["markdown"]
    meta = api.world.packs.run_meta("haneul", prior["id"])
    integrity = json.loads(api.world.packs.run_file("haneul", prior["id"], "integrity.json"))
    groups = json.loads(api.world.packs.run_file("haneul", prior["id"], "scoring-groups.json"))
    meta["kiln_run"].update(telemetry={"input_token_reduction_pct": 80}, eval_loss_best=.4, best_epoch=2,
                            reward_margin_last=.2, train_count=90, val_count=10)
    rendered = report.render(meta, integrity, integrity["items"], groups)
    assert "judge" not in rendered.lower()
    assert "Catastrophic Forgetting" in rendered and "80%" in rendered and "epoch 2" in rendered
    assert "90 / 10" in rendered


@pytest.mark.parametrize("optional", ["valid", "invalid_json", "invalid_shape", "invalid_summary", "absent"])
def test_benchmark_legacy_fallback_and_mixed_runs(tmp_path, optional):
    metas = []
    for index, method in enumerate(("sft", "dpo", "orpo")):
        folder = tmp_path / "runs" / str(index)
        folder.mkdir(parents=True)
        if optional == "valid":
            (folder / "results.json").write_text(json.dumps({"forgetting": [{"base_score": .8, "adpt_score": .7}]}))
            (folder / "judge.json").write_text(json.dumps({"summary": {"adapter_win_rate_pct": 50}}))
        elif optional != "absent":
            for name in ("results.json", "judge.json"):
                raw = {"invalid_shape": "[1]", "invalid_summary": '{"summary":["bad"]}'}.get(optional, "bad")
                (folder / name).write_text(raw)
        metas.append({"run": str(index), "model": "model", "verified": index != 2, "pass": index == 0,
                      "method": method, "by_type": {"재현": {"base": .5, "adapter": .8}},
                      "kiln_run": {"telemetry": {"input_token_reduction_pct": -10}, "eval_loss_best": .2}})
    result = benchmark.summarize_pack(tmp_path, metas)
    assert result["count"] == 3
    assert result["runs"][0]["base_v2_avg"] == .5 and result["runs"][0]["adapter_v2_avg"] == .8
    assert "--10" not in result["markdown"] and "-10%" in result["markdown"]
    assert "판정 없음" in result["markdown"]
    for row in result["runs"]:
        assert (row["forgetting"] is not None) is (optional == "valid")
        assert (row["judge"] is not None) is (optional == "valid")
    assert benchmark.summarize_pack(tmp_path, [])["runs"] == []


@pytest.mark.parametrize("bad", ["../escape", "/adapter/escape", "adapter/../escape", "adapter\\escape", "adapter/C:escape"])
def test_export_archive_rejects_unsafe_paths(export_script, tmp_path, bad):
    adapter = uploaded_adapter(tmp_path, [(bad, b"bad")])
    with pytest.raises(ValueError, match="under adapter"):
        export_script.unpack_adapter(adapter, tmp_path / "unpacked")
    assert not (tmp_path / "escape").exists()


def test_manual_source_cannot_spoof_mining_counts(tmp_path):
    (tmp_path / "dataset").mkdir()
    (tmp_path / "dataset/dpo.jsonl").write_text(json.dumps({
        "prompt": "q", "chosen": "yes", "rejected": "no", "source": "mined_eval"}))
    assert dpo.build_preferences(tmp_path)[0]["counts"] == {"manual": 1, "mined": 0, "total": 1}


def test_session_judge_failure_stops_model_fetch(api, completed_run, judge_model, monkeypatch):
    judge_model["session"] = "test"
    pending = submit_job(api, "kiln.judge", completed_run[1]["id"], model=judge_model["name"])
    stopped = []
    monkeypatch.setattr(kiln.prompt_kind, "stop_fetch", lambda ctx: stopped.append(ctx.id))
    monkeypatch.setattr(kiln.prompt_kind, "call_model", lambda *args: "invalid")
    final = execute(api, pending)
    assert final["state"] == "failed" and stopped == [pending["id"]]


@pytest.mark.parametrize("kind", ["kiln.judge", "kiln.export"])
def test_unverified_run_rejected(api, baked, judge_model, kind):
    cli, _ = baked
    cli.tamper = True
    prior = execute(api, submit_bake(api))
    params = {"pack": "haneul", "run": prior["id"]}
    if kind == "kiln.judge":
        params["model"] = judge_model["name"]
    assert api("POST", "/jobs", json={"kind": kind, "params": params}).status_code == 400


def test_legacy_judge_pins_canon_at_admission(api, completed_run, judge_model, monkeypatch):
    _, prior = completed_run
    path = run_dir(api, prior) / "meta.json"
    meta = json.loads(path.read_bytes())
    meta.pop("canon")
    path.write_text(json.dumps(meta), encoding="utf-8")
    pending = submit_job(api, "kiln.judge", prior["id"], model=judge_model["name"])
    canon = pending["conditions"]["canon"]
    write(api, "canon.md", b"new canon")
    monkeypatch.setattr(kiln.prompt_kind, "call_model", lambda ctx, m, s, u:
                        judge_json() if canon.strip() in u else "wrong canon")
    assert api.workers["prompt"].run_once()
    assert api.world.jobs.get(pending["id"])["state"] == "succeeded"
    response = api("POST", "/jobs", json={"kind": "kiln.judge", "params": {
        "pack": "haneul", "run": prior["id"], "model": judge_model["name"]}})
    assert response.status_code == 400


def test_repeated_training_attempt_does_not_package_stale_adapter_files(script, job):
    script.run(job, Backend(job["out"]), job["out"])
    out = Path(job["out"])
    (out / "adapter/stale.bin").write_bytes(b"stale")
    script.run(job, Backend(job["out"]), job["out"])
    assert (out / "done.json").is_file() and not (out / "error.json").exists()
    assert not (out / "adapter/stale.bin").exists()


def test_cancel_during_export_publication_keeps_previous_file(api, export_sidecar, monkeypatch):
    from world_maker import packs
    _, prior = export_sidecar
    first = execute(api, submit_job(api, "kiln.export", prior["id"]))
    assert first["state"] == "succeeded"
    folder = run_dir(api, prior) / "exports"
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    pending = submit_job(api, "kiln.export", prior["id"])
    copyfile = packs.shutil.copyfile

    def cancel(source, dest):
        result = copyfile(source, dest)
        assert api("POST", f"/jobs/{pending['id']}/cancel").status_code == 200
        return result

    monkeypatch.setattr(packs.shutil, "copyfile", cancel)
    final = execute(api, pending)
    assert final["state"] == "cancelled"
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
