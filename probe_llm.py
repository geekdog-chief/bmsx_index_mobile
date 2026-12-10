# -*- coding: utf-8 -*-
"""对指定 Ollama 模型运行一次 7 条格式服从性探针。"""

import json
import os
import random
import sys
from pathlib import Path

import llm_overlay as lo


ROOT = Path(__file__).resolve().parent
PROBE_DIR = ROOT / "data" / "model_probes"
PROBE_SEED = 20261210
PROBE_SIZE = 7


def select_probe_posts():
    posts_by_id = {post["id"]: post for post in lo.collect_posts()}
    if not lo.STORE.exists():
        raise FileNotFoundError(f"评分库不存在: {lo.STORE}")
    scores = json.loads(lo.STORE.read_text(encoding="utf-8"))
    candidates = {direction: [] for direction in range(-3, 4)}
    for score in scores:
        if not isinstance(score, dict):
            continue
        pid = str(score.get("id") or "")
        post = posts_by_id.get(pid)
        direction = score.get("direction")
        if post and isinstance(direction, int) and not isinstance(direction, bool):
            if direction in candidates:
                candidates[direction].append(post)

    rng = random.Random(PROBE_SEED)
    selected = []
    for direction in range(-3, 4):
        options = sorted(candidates[direction], key=lambda post: post["id"])
        if not options:
            raise ValueError(f"找不到已有方向为 {direction} 且可重打的帖子")
        selected.append(rng.choice(options))
    if len(selected) != PROBE_SIZE:
        raise AssertionError(f"探针条数异常: {len(selected)}")
    return selected


def main():
    model = sys.argv[1] if len(sys.argv) > 1 else lo.MODEL
    lo.MODEL = model
    os.environ[lo.SCHEMA_ENV] = "1"
    batch = select_probe_posts()
    user = lo.USER_PREFIX + json.dumps({"posts": batch}, ensure_ascii=False)
    raw = lo.chat(user)

    safe_model = "".join(c if c.isalnum() or c in "._-" else "_" for c in model)
    output = PROBE_DIR / f"{safe_model}.txt"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(raw, encoding="utf-8")

    try:
        lo.validate_batch(lo.parse_scores(raw), batch)
    except (ValueError, KeyError, TypeError) as exc:
        print(f"{model}: 格式校验失败: {exc}; 原始输出已保存到 {output}", file=sys.stderr)
        return 1
    print(f"{model}: 7/7 条通过结构校验; 原始输出已保存到 {output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
