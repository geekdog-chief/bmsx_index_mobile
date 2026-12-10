import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import llm_overlay as lo
import validate_model as vm


class TestModelSchema(unittest.TestCase):
    def test_schema_is_default_and_can_be_disabled(self):
        with patch.dict(os.environ, {}, clear=True):
            schema = lo.score_format()
        item = schema["items"]
        expected = {
            "id", "direction", "fear", "greed", "fomo", "panic",
            "newcomer", "sarcasm", "ai_marketing", "persona", "reason",
        }
        self.assertEqual(schema["type"], "array")
        self.assertEqual(set(item["properties"]), expected)
        self.assertEqual(set(item["required"]), expected)
        self.assertFalse(item["additionalProperties"])
        self.assertEqual(item["properties"]["persona"]["enum"], list(lo.PERSONA_CHOICES))

        with patch.dict(os.environ, {lo.SCHEMA_ENV: "0"}):
            self.assertEqual(lo.score_format(), "json")
        with patch.dict(os.environ, {lo.SCHEMA_ENV: "1"}):
            schema = lo.score_format()
        self.assertEqual(schema["type"], "array")

    def test_group_report_waits_for_noise_floor_comparison(self):
        old = {
            str(i): {"id": str(i), "direction": i % 3 - 1, "persona": "retail"}
            for i in range(80)
        }
        new = {pid: dict(score) for pid, score in old.items()}
        report = vm.build_report(old, new, [], "gemma4:12b")
        self.assertTrue(report["run_complete"])
        self.assertIsNone(report["passed"])
        self.assertIsNone(report["warning"])

        for index in range(5):
            new[str(index)] = {"id": str(index), "direction": 1, "persona": "novice"}
        report = vm.build_report(old, new, [], "gemma4:12b")
        self.assertTrue(report["run_complete"])
        self.assertIsNotNone(report["warning"])

        for index in range(10):
            new[str(index)] = {"id": str(index), "direction": 1, "persona": "novice"}
        report = vm.build_report(old, new, [], "gemma4:12b")
        self.assertTrue(report["run_complete"])

    def test_validation_report_records_runtime_and_id_missing_density(self):
        old = {
            str(i): {"id": str(i), "direction": 0, "persona": "retail"}
            for i in range(2)
        }
        metrics = {
            "chat_responses": 3,
            "requested_id_slots": 10,
            "missing_ids": 2,
            "responses_with_missing_ids": 1,
            "malformed_responses": 0,
        }
        report = vm.build_report(
            old, old, [], "gemma4:12b", schema_enabled=False, metrics=metrics, wall_time=12.5,
            sample_size=2,
        )
        self.assertEqual(report["runtime"]["wall_time_seconds"], 12.5)
        self.assertEqual(report["runtime"]["id_missing_density"], 0.2)
        self.assertEqual(report["runtime"]["responses_with_missing_ids"], 1)

    def test_noise_floor_comparison_accepts_neutral_complete_faster_experiment(self):
        old = {
            str(i): {"id": str(i), "direction": i % 3 - 1, "persona": "retail"}
            for i in range(80)
        }
        control_metrics = {
            "chat_responses": 67, "requested_id_slots": 304, "missing_ids": 177,
            "responses_with_missing_ids": 47, "malformed_responses": 0,
        }
        experiment_metrics = {
            "chat_responses": 12, "requested_id_slots": 80, "missing_ids": 0,
            "responses_with_missing_ids": 0, "malformed_responses": 0,
        }
        control = vm.build_report(
            old, old, [], "gemma4:12b", False, control_metrics, 875.8
        )
        control["sample_ids"] = sorted(old)
        experiment_scores = {pid: dict(score) for pid, score in old.items()}
        changed = 0
        for pid, score in experiment_scores.items():
            if score["direction"] != 0 and changed < 16:
                score["direction"] = -score["direction"]
                changed += 1
        experiment = vm.build_report(
            old, experiment_scores, [], "gemma4:12b", True, experiment_metrics, 336.8
        )
        experiment["sample_ids"] = sorted(old)
        comparison = vm.build_noise_floor_comparison(control, experiment)
        self.assertTrue(comparison["passed"])
        self.assertEqual(comparison["schema_minus_control_distribution"]["mean"], 0)
        self.assertEqual(comparison["runtime_comparison"]["speedup_vs_control"], 875.8 / 336.8)


if __name__ == "__main__":
    unittest.main()
