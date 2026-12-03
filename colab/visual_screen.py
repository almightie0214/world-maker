"""Colab 작업 칸: 그림마다 가장 큰 얼굴의 임베딩(insightface buffalo_l)을 적는다. 고르는 일은 PC가 한다.

    python visual_screen.py <작업 폴더>/job.json   # job: {"images": [이름, ...]}

끝나면 같은 폴더에 results.json({"faces": {이름: {"emb", "det", "faces"}}})과 done.json(파일 크기·SHA-256),
실패하면 error.json({"phase", "error"}). visual_train.py도 이 모듈의 embedder·finish를 쓴다.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path


def write_json(path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")  # 상태를 읽는 쪽이 반쪽 JSON을 보지 않게
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def file_info(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return {"sha256": digest.hexdigest(), "bytes": path.stat().st_size}


def finish(root, results, extra=()):
    write_json(root / "results.json", results)
    write_json(root / "done.json", {"files": {n: file_info(root / n) for n in ("results.json", *extra)}})


def embedder():
    """(그림 경로) -> {"emb", "det", "faces"}. 처음이면 insightface를 설치한다."""
    try:
        import insightface  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "insightface", "onnxruntime-gpu"], check=True)
    import cv2
    from insightface.app import FaceAnalysis
    app = FaceAnalysis(name="buffalo_l", providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
    app.prepare(ctx_id=0, det_size=(640, 640))

    def embed(path):
        img = cv2.imread(str(path))
        found = app.get(img) if img is not None else []
        if not found:
            return {"emb": None, "det": 0.0, "faces": 0}
        face = max(found, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
        return {"emb": [round(float(x), 6) for x in face.normed_embedding],
                "det": round(float(face.det_score), 4), "faces": len(found)}
    return embed


def main(job_path):
    root = Path(job_path).parent
    phase = "load"
    try:
        job = json.loads(Path(job_path).read_text(encoding="utf-8"))
        embed = embedder()
        phase = "embed"
        finish(root, {"faces": {name: embed(root / name) for name in job["images"]}})
    except Exception as error:
        write_json(root / "error.json", {"phase": phase, "error": f"{type(error).__name__}: {error}"})
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1])
