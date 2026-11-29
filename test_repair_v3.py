"""Contrôles locaux du pilote, avec vrai pytest et réponses modèle simulées.

Lancer : python -m unittest -v test_repair_v3
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from repair_v3 import (
    evaluate, experiment_hash, files_hash, inventory, load_records,
    repair, run_process, validate_patch,
)


BAD = "def add(a, b):\n    return a\n"
GOOD = "def add(a, b):\n    return a + b\n"
TEST = "from demo import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
PATCH = json.dumps({"diagnosis": "Le second opérande est ignoré.", "old": "return a", "new": "return a + b"})


class FakeModel:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        reply = next(self.replies)
        if isinstance(reply, BaseException):
            raise reply
        return SimpleNamespace(content=reply, usage_metadata={"total_tokens": 20}, response_metadata={})


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        folder = self.root / "bugs" / "quix_demo"
        folder.mkdir(parents=True)
        (folder / "demo.py").write_text(BAD, encoding="utf-8")
        (folder / "test_demo.py").write_text(TEST, encoding="utf-8")
        (folder / "demo.json").write_text('[2, 3, 5]', encoding="utf-8")
        self.files = inventory(folder)
        self.cfg = {
            "project_name": "test-v3", "max_model_calls": 3, "test_timeout_s": 5,
            "max_context_chars": 24000, "seed": 42, "source_map": {},
        }

    def run_repair(self, replies, **kwargs):
        model = FakeModel(replies)
        record = repair(self.root, self.cfg, "prompt", "quix_demo",
                        model_factory=lambda cfg, rec: model, **kwargs)
        return record, model

    def test_success_uses_one_request_and_real_tests(self):
        record, model = self.run_repair([PATCH])
        self.assertEqual(record["status"], "repaired")
        self.assertTrue(record["repaired"])
        self.assertEqual(model.calls, 1)
        self.assertEqual(record["initial_tests"]["status"], "failed")
        self.assertEqual(record["final_tests"]["tests_executed"], 1)
        self.assertEqual(record["final_source"], GOOD)
        self.assertEqual(inventory(self.root / "bugs" / "quix_demo"), self.files)
        stored = json.loads(Path(record["record_path"]).read_text())
        self.assertEqual(stored["attempts"][0]["patch"]["old"], "return a")

    def test_format_and_syntax_retries_share_budget(self):
        invalid_syntax = json.dumps({"diagnosis": "Test", "old": "return a", "new": "return ("})
        record, model = self.run_repair(["not json", invalid_syntax, PATCH])
        self.assertTrue(record["repaired"])
        self.assertEqual(model.calls, 3)
        self.assertEqual([a["status"] for a in record["attempts"]],
                         ["patch_rejected", "patch_rejected", "evaluated"])

    def test_never_a_fourth_request(self):
        record, model = self.run_repair(["invalid"] * 4)
        self.assertEqual(record["status"], "budget_exhausted")
        self.assertEqual(model.calls, 3)
        self.assertFalse(record["repaired"])

    def test_failed_patch_feedback_then_success(self):
        wrong = json.dumps({"diagnosis": "Mauvaise piste", "old": "return a", "new": "return a - b"})
        fixed = json.dumps({"diagnosis": "Il faut additionner", "old": "return a - b", "new": "return a + b"})
        record, model = self.run_repair([wrong, fixed])
        self.assertTrue(record["repaired"])
        self.assertEqual(model.calls, 2)
        payload = json.loads(record["attempts"][1]["context"])
        self.assertIn("return a - b", payload["current_source"])
        self.assertEqual(payload["latest_tests"]["status"], "failed")

    def test_repeated_version_is_rejected_without_test(self):
        wrong = json.dumps({"diagnosis": "Piste", "old": "return a", "new": "return a - b"})
        revert = json.dumps({"diagnosis": "Retour", "old": "return a - b", "new": "return a"})
        record, _ = self.run_repair([wrong, revert, "invalid"])
        self.assertEqual(record["attempts"][1]["status"], "patch_rejected")
        self.assertNotIn("tests", record["attempts"][1])

    def test_api_error_is_recorded_without_retry(self):
        record, model = self.run_repair([RuntimeError("serveur indisponible"), PATCH])
        self.assertEqual(record["status"], "model_error")
        self.assertEqual(model.calls, 1)
        self.assertTrue(Path(record["record_path"]).is_file())

    def test_already_passing_uses_no_request(self):
        (self.root / "bugs/quix_demo/demo.py").write_text(GOOD)
        record, model = self.run_repair([])
        self.assertEqual(record["status"], "already_passing")
        self.assertFalse(record["repaired"])
        self.assertEqual(model.calls, 0)

    def test_no_tests_cannot_count_as_success(self):
        files = {"demo.py": GOOD.encode()}
        verdict = evaluate(files, "demo.py", GOOD, self.root / "empty", 5)
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["status"], "test_infrastructure_error")

    def test_only_skipped_tests_cannot_count_as_success(self):
        files = {"demo.py": GOOD.encode(), "test_demo.py": b'import pytest\n\n@pytest.mark.skip\ndef test_skip():\n    pass\n'}
        verdict = evaluate(files, "demo.py", GOOD, self.root / "skip", 5)
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["tests_executed"], 0)

    def test_data_mutation_is_detected_even_when_tests_pass(self):
        code = GOOD + '\nfrom pathlib import Path\nPath("demo.json").write_text("[]")\n'
        verdict = evaluate(self.files, "demo.py", code, self.root / "mutation", 5)
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["status"], "integrity_error")
        self.assertIn("demo.json", verdict["files_changed_during_tests"])

    def test_new_file_during_tests_is_detected(self):
        code = GOOD + '\nfrom pathlib import Path\nPath("extra.py").write_text("x=1")\n'
        verdict = evaluate(self.files, "demo.py", code, self.root / "extra", 5)
        self.assertEqual(verdict["status"], "integrity_error")

    def test_each_evaluation_starts_from_originals(self):
        first = evaluate(self.files, "demo.py", GOOD, self.root / "first", 5)
        Path(first["workspace"], "demo.json").write_text("modified afterwards")
        second = evaluate(self.files, "demo.py", GOOD, self.root / "second", 5)
        self.assertTrue(second["passed"])
        self.assertEqual(Path(second["workspace"], "demo.json").read_bytes(), self.files["demo.json"])

    def test_collection_error_can_be_repaired(self):
        (self.root / "bugs/quix_demo/demo.py").write_text(BAD + "\nundefined_name\n")
        patch = json.dumps({"diagnosis": "Instruction parasite et addition", "old": BAD + "\nundefined_name\n", "new": GOOD})
        record, _ = self.run_repair([patch])
        self.assertEqual(record["initial_tests"]["status"], "collection_error")
        self.assertTrue(record["repaired"])

    def test_compile_rejects_return_outside_function(self):
        patch = json.dumps({"diagnosis": "Erreur", "old": BAD, "new": "return 5\n"})
        with self.assertRaises(SyntaxError):
            validate_patch(patch, BAD, "demo.py")

    def test_exact_patch_validation(self):
        for old, new in [("", "x"), ("missing", "x"), ("return a", "return a")]:
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                validate_patch(json.dumps({"diagnosis": "test", "old": old, "new": new}), BAD, "demo.py")
        with self.assertRaises(ValueError):
            validate_patch(PATCH, BAD + BAD, "demo.py")

    def test_output_cannot_choose_a_file_path(self):
        patch = json.loads(PATCH)
        patch["path"] = "test_demo.py"
        with self.assertRaises(ValueError):
            validate_patch(json.dumps(patch), BAD, "demo.py")

    def test_protected_source_override_is_rejected(self):
        self.cfg["source_map"] = {"quix_demo": "test_demo.py"}
        record, model = self.run_repair([])
        self.assertEqual(record["status"], "execution_error")
        self.assertEqual(model.calls, 0)

    def test_shortest_paths_is_not_mistaken_for_test_file(self):
        folder = self.root / "bugs/quix_shortest_paths"
        folder.mkdir()
        (folder / "shortest_paths.py").write_text("x=1\n")
        def already_ok(*args):
            return {"passed": True, "status": "passed", "output": ""}
        record = repair(self.root, self.cfg, "p", "quix_shortest_paths", evaluator=already_ok)
        self.assertEqual(record["status"], "already_passing")

    def test_long_source_is_not_silently_truncated(self):
        self.cfg["max_context_chars"] = 50
        record, model = self.run_repair([PATCH])
        self.assertEqual(record["status"], "context_too_large")
        self.assertEqual(model.calls, 0)

    def test_interrupt_leaves_a_record(self):
        record, model = self.run_repair([KeyboardInterrupt()])
        self.assertEqual(record["status"], "interrupted")
        stored = json.loads(Path(record["record_path"]).read_text())
        self.assertEqual(stored["n_model_calls"], 1)

    def test_trial_paths_cannot_collide(self):
        one, _ = self.run_repair([PATCH])
        two, _ = self.run_repair([PATCH])
        self.assertNotEqual(one["record_path"], two["record_path"])
        self.assertNotEqual(one["final_tests"]["workspace"], two["final_tests"]["workspace"])

    def test_resume_rejects_changed_experiment_and_dataset(self):
        self.run_repair([PATCH])
        self.assertEqual(len(load_records(self.root, self.cfg, "prompt")), 1)
        with self.assertRaises(ValueError):
            load_records(self.root, self.cfg, "changed prompt")
        (self.root / "bugs/quix_demo/demo.json").write_text("[]")
        with self.assertRaises(ValueError):
            load_records(self.root, self.cfg, "prompt")

    def test_timeout_really_kills_process_group(self):
        pidfile = self.root / "child_pid"
        script = (
            "import subprocess,sys,time\n"
            "from pathlib import Path\n"
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
            f"Path({str(pidfile)!r}).write_text(str(child.pid))\n"
            "time.sleep(60)\n"
        )
        verdict = run_process([sys.executable, "-c", script], self.root, 1,
                              self.root / "timeout.log", dict(os.environ))
        self.assertTrue(verdict["timed_out"])
        child = int(pidfile.read_text())
        stat = Path(f"/proc/{child}/stat")
        # Un descendant peut brièvement subsister comme zombie, mais ne tourne plus.
        self.assertTrue(not stat.exists() or stat.read_text().split()[2] == "Z")

    def test_evaluator_timeout_is_not_reported_as_repaired(self):
        code = "import time\ntime.sleep(60)\n" + GOOD
        verdict = evaluate(self.files, "demo.py", code, self.root / "slow", 1)
        self.assertEqual(verdict["status"], "test_timeout")
        self.assertFalse(verdict["passed"])


if __name__ == "__main__":
    unittest.main()
