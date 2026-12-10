# -*- coding: utf-8 -*-
"""用生产评分管道对 STORE 确定性抽样重打并校验评分分布。"""

import json
import random
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

import llm_overlay as lo


ROOT = Path(__file__).resolve().parent
REPORT_DIR = ROOT / "data"
SAMPLE_SIZE = 80
RANDOM_SEED = 20261210
B = 7
WARNING_RATE = 0.95
NOISE_BAND = (0.75, 0.85)
EXPECTED_SCHEMA_RESPONSES = (10, 15)
SCHEMA_WALL_TIME_TARGET_SECONDS = 150


def select_sample(size=SAMPLE_SIZE):
    posts_by_id = {post["id"]: post for post in lo.collect_posts()}
    if not lo.STORE.exists():
        raise FileNotFoundError(f"评分库不存在: {lo.STORE}")
    scores = json.loads(lo.STORE.read_text(encoding="utf-8"))
    candidates = {}
    for score in scores:
        if not isinstance(score, dict):
            continue
        pid = str(score.get("id") or "")
        post = posts_by_id.get(pid)
        if post is not None and pid not in candidates:
            candidates[pid] = (post, lo.norm(score))
    eligible = [candidates[pid] for pid in sorted(candidates)]
    if len(eligible) < size:
        raise ValueError(f"可重打且有合法旧评分的帖子只有 {len(eligible)} 条，少于 {size}")
    return random.Random(RANDOM_SEED).sample(eligible, size)


def direction_sign(value):
    return (value > 0) - (value < 0)


def _distribution(values):
    return {"mean": statistics.mean(values), "std": statistics.pstdev(values)}


def build_report(
    old_by_id, new_by_id, failed_ids, model, schema_enabled=False, metrics=None,
    wall_time=0.0, sample_size=SAMPLE_SIZE
):
    if metrics is None:
        metrics = {
            "chat_responses": 0,
            "requested_id_slots": 0,
            "missing_ids": 0,
            "responses_with_missing_ids": 0,
            "malformed_responses": 0,
        }
    paired_ids = sorted(set(old_by_id) & set(new_by_id))
    old_directions = [old_by_id[pid]["direction"] for pid in paired_ids]
    new_directions = [new_by_id[pid]["direction"] for pid in paired_ids]
    old_distribution = _distribution(old_directions) if paired_ids else None
    new_distribution = _distribution(new_directions) if paired_ids else None

    sign_matches = sum(
        direction_sign(old_by_id[pid]["direction"]) == direction_sign(new_by_id[pid]["direction"])
        for pid in paired_ids
    )
    persona_matches = sum(
        old_by_id[pid]["persona"] == new_by_id[pid]["persona"] for pid in paired_ids
    )
    paired_count = len(paired_ids)
    sign_rate = sign_matches / paired_count if paired_count else 0.0
    persona_rate = persona_matches / paired_count if paired_count else 0.0
    run_complete = paired_count == sample_size and not failed_ids
    return {
        "model": model,
        "schema_enabled": schema_enabled,
        "sample_size": sample_size,
        "rescored_count": len(new_by_id),
        "paired_count": paired_count,
        "failed_ids": sorted(failed_ids),
        "direction_sign_agreement": {
            "matches": sign_matches,
            "total": paired_count,
            "rate": sign_rate,
        },
        "persona_agreement": {
            "matches": persona_matches,
            "total": paired_count,
            "rate": persona_rate,
        },
        "direction_distribution": {
            "old": old_distribution,
            "new": new_distribution,
            "std_method": "population (ddof=0)",
            "mean_delta_new_minus_old": (
                new_distribution["mean"] - old_distribution["mean"] if paired_count else None
            ),
            "std_delta_new_minus_old": (
                new_distribution["std"] - old_distribution["std"] if paired_count else None
            ),
        },
        "runtime": {
            "wall_time_seconds": wall_time,
            "chat_responses": metrics["chat_responses"],
            "requested_id_slots": metrics["requested_id_slots"],
            "missing_ids": metrics["missing_ids"],
            "responses_with_missing_ids": metrics["responses_with_missing_ids"],
            "id_missing_density": (
                metrics["missing_ids"] / metrics["requested_id_slots"]
                if metrics["requested_id_slots"] else 0.0
            ),
            "malformed_responses": metrics["malformed_responses"],
        },
        "thresholds": {"warning_if_either_rate_below": WARNING_RATE},
        "warning": (
            "一致率低于95%，需警惕约束解码改变分布"
            if min(sign_rate, persona_rate) < WARNING_RATE else None
        ),
        "run_complete": run_complete,
        "passed": None,
        "conclusion": "已完成重打；最终结论需对照噪声底报告",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def build_noise_floor_comparison(control, experiment):
    if control["sample_ids"] != experiment["sample_ids"]:
        raise ValueError("schema/no-schema 两组 sample_ids 不一致")
    control_direction = control["direction_distribution"]["new"]
    experiment_direction = experiment["direction_distribution"]["new"]
    control_runtime = control["runtime"]
    experiment_runtime = experiment["runtime"]
    direction_rate = experiment["direction_sign_agreement"]["rate"]
    response_count = experiment_runtime["chat_responses"]
    passed = (
        experiment["rescored_count"] == SAMPLE_SIZE
        and not experiment["failed_ids"]
        and experiment_runtime["missing_ids"] == 0
        and EXPECTED_SCHEMA_RESPONSES[0] <= response_count <= EXPECTED_SCHEMA_RESPONSES[1]
        and NOISE_BAND[0] <= direction_rate <= NOISE_BAND[1]
        and experiment["persona_agreement"]["rate"] >= control["persona_agreement"]["rate"]
        and experiment_runtime["wall_time_seconds"] < control_runtime["wall_time_seconds"]
    )
    return {
        "model": experiment["model"],
        "sample_size": SAMPLE_SIZE,
        "same_fixed_sample": True,
        "control": {
            "schema_enabled": False,
            "direction_sign_agreement": control["direction_sign_agreement"],
            "persona_agreement": control["persona_agreement"],
            "direction_distribution": control["direction_distribution"]["new"],
            "runtime": control_runtime,
        },
        "experiment": {
            "schema_enabled": True,
            "direction_sign_agreement": experiment["direction_sign_agreement"],
            "persona_agreement": experiment["persona_agreement"],
            "direction_distribution": experiment_direction,
            "runtime": experiment_runtime,
        },
        "schema_minus_control_distribution": {
            "mean": experiment_direction["mean"] - control_direction["mean"],
            "std": experiment_direction["std"] - control_direction["std"],
        },
        "agreement_rate_delta_vs_control": {
            "direction_sign": (
                experiment["direction_sign_agreement"]["rate"]
                - control["direction_sign_agreement"]["rate"]
            ),
            "persona": (
                experiment["persona_agreement"]["rate"]
                - control["persona_agreement"]["rate"]
            ),
        },
        "runtime_comparison": {
            "speedup_vs_control": (
                control_runtime["wall_time_seconds"] / experiment_runtime["wall_time_seconds"]
            ),
            "wall_time_target_seconds": SCHEMA_WALL_TIME_TARGET_SECONDS,
            "wall_time_target_ratio": (
                experiment_runtime["wall_time_seconds"] / SCHEMA_WALL_TIME_TARGET_SECONDS
            ),
            "responses_expected_range": list(EXPECTED_SCHEMA_RESPONSES),
            "direction_neutral_noise_band": list(NOISE_BAND),
        },
        "passed": passed,
        "conclusion": (
            "分布落在无 schema 噪声带内、格式稳定且快于对照；schema 默认开启。"
            if passed else "未通过 schema 启用门槛；默认保持关闭。"
        ),
    }


def main():
    model = sys.argv[1] if len(sys.argv) > 1 else lo.MODEL
    lo.MODEL = model
    schema_enabled = lo.score_format() != "json"
    sample = select_sample()
    posts = [post for post, _ in sample]
    old_by_id = {score["id"]: score for _, score in sample}
    new_by_id = {}
    failed_ids = []
    metrics = {
        "chat_responses": 0,
        "requested_id_slots": 0,
        "missing_ids": 0,
        "responses_with_missing_ids": 0,
        "malformed_responses": 0,
    }

    original_chat = lo.chat

    def measured_chat(user):
        payload = json.loads(user[len(lo.USER_PREFIX):])
        requested_ids = {str(post["id"]) for post in payload["posts"]}
        raw = original_chat(user)
        metrics["chat_responses"] += 1
        metrics["requested_id_slots"] += len(requested_ids)
        try:
            response = lo.parse_scores(raw)
        except (ValueError, json.JSONDecodeError):
            metrics["malformed_responses"] += 1
            return raw
        returned_ids = {
            str(item["id"]) for item in response
            if isinstance(item, dict) and item.get("id") is not None
        }
        missing_ids = requested_ids - returned_ids
        metrics["missing_ids"] += len(missing_ids)
        if missing_ids:
            metrics["responses_with_missing_ids"] += 1
        return raw

    start_time = time.perf_counter()
    lo.chat = measured_chat
    try:
        for start in range(0, len(posts), B):
            got, failed = lo._score_batch(posts[start:start + B])
            new_by_id.update(got)
            failed_ids.extend(failed)
    finally:
        lo.chat = original_chat
    wall_time = time.perf_counter() - start_time

    report = build_report(
        old_by_id, new_by_id, failed_ids, model, schema_enabled, metrics, wall_time
    )
    report["sample_ids"] = sorted(old_by_id)
    suffix = "schema_repeat" if schema_enabled else "no_schema"
    report_path = REPORT_DIR / f"model_validation_gemma4_12b_{suffix}.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    if schema_enabled:
        control_path = REPORT_DIR / "model_validation_gemma4_12b_no_schema.json"
        if control_path.exists():
            control = json.loads(control_path.read_text(encoding="utf-8"))
            comparison = build_noise_floor_comparison(control, report)
            report["noise_floor_comparison"] = comparison
            report["passed"] = comparison["passed"]
            report["conclusion"] = comparison["conclusion"]
            comparison_path = REPORT_DIR / "model_validation_gemma4_12b_noise_floor.json"
            comparison_path.write_text(
                json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    elif report["run_complete"]:
        report["conclusion"] = "对照组已完成；需与 schema 实验组比较"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("结论: " + report["conclusion"])
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
