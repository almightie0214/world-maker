"""학습 행과 그 UTF-8 바이트의 내용 해시를 계산한다. 파일을 쓰지 않는다."""

import hashlib
import json


def build(package):
    rows = [{"messages": [{"role": "user", "content": item["prompt"]},
                          {"role": "assistant", "content": item["response"]}],
             "source_id": item["id"], "format": item["format"]}
            for item in package["items"]]
    train = ("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n").encode("utf-8")
    return {"version": hashlib.sha256(train).hexdigest()[:12], "rows": rows, "train": train}
