"""O01 manifest checks, §4.7 vectors, and offline submit regressions."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from orchestrator import kb


def manifest():
    return {
        "schema_version": "0.1",
        "job_id": "job-000001",
        "request_key": "request-000001",
        "mode": "engineering",
        "input_ref": "sha256:" + "0" * 64,
        "policy_ref": "sha256:" + "1" * 64,
        "recipe_id": "build-review-verify-v1",
        "roles": {"builder": "codex", "reviewer": "claude"},
        "evaluator_id": "synthetic-python-v1",
        "limits": {
            "timeout_seconds": 1800,
            "max_attempts_per_stage": 2,
            "max_review_rounds": 2,
            "max_artifact_bytes": 52428800,
        },
        "deadline_at": None,
    }


class HashTests(unittest.TestCase):
    def setUp(self):
        self.authorization = {"b": [1, 2, {"z": True, "a": None}], "a": "配置", "approval": {"x": 1}}

    def test_canonical_policy_json(self):
        authorization = dict(self.authorization)
        del authorization["approval"]
        self.assertEqual(
            kb.canonical_json(authorization),
            '{"a":"配置","b":[1,2,{"a":null,"z":true}]}'.encode("utf-8"),
        )

    def test_policy_hash(self):
        self.assertEqual(kb.policy_hash(self.authorization),
                         "sha256:079d500d1852c80149579a9f76d0ce4dd303fbc2423100aa3d0514d7750a0cbc")
        self.assertIn("approval", self.authorization)

    def test_artifact_hash_vectors(self):
        # These are §4.7 literal vectors, with no parsing of an artifact by the orchestrator.
        cases = (
            ([], "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
            ([("a.txt", "f", b"hello\n")], "490e9b050b6317817fedd12b8e2929290296ce1964ec6023cf6905dca9cf3379"),
            ([("bin/run", "x", b"#!/bin/sh\n"), ("bin", "d", None)],
             "bdb865175a0b70f2a26e1bc1408442471fef69fed9c3ce636ce01c94dd0b8b51"),
        )
        for entries, expected in cases:
            with self.subTest(entries=entries):
                encoded = b"".join(
                    f"{path}\0{kind}\0{hashlib.sha256(data).hexdigest() if data is not None else '-'}\n".encode("utf-8")
                    for path, kind, data in sorted(entries, key=lambda entry: entry[0].encode("utf-8"))
                )
                self.assertEqual(kb.sha256_ref(encoded), "sha256:" + expected)

    def test_canonical_json_rejects_float_and_nonstring_key(self):
        with self.assertRaisesRegex(kb.ManifestError, "^M02:"):
            kb.canonical_json({"a": [1.5]})
        with self.assertRaisesRegex(kb.ManifestError, "^M01:"):
            kb.canonical_json({"a": {1: None}})


class ManifestTests(unittest.TestCase):
    def test_valid_manifests(self):
        self.assertEqual(kb.validate_manifest(manifest()), [])
        single = dict(manifest(), mode="evaluation", recipe_id="single-v1",
                      roles={"builder": "claude", "reviewer": None}, deadline_at="2026-12-08T23:59:59Z")
        self.assertEqual(kb.validate_manifest(single), [])

    def test_strict_parser_rejects_duplicate_keys_at_every_depth(self):
        for raw in (b'{"a":1,"a":2}', b'{"roles":{"builder":"claude","builder":"codex"}}'):
            with self.subTest(raw=raw), self.assertRaisesRegex(kb.ManifestError, "^M01: duplicate key"):
                kb.strict_loads(raw)

    def test_strict_parser_rejects_floats_and_constants(self):
        for value in ("1.0", "1e2", "1e999", "NaN", "Infinity", "-Infinity"):
            with self.subTest(value=value), self.assertRaisesRegex(kb.ManifestError, "^M02:"):
                kb.strict_loads('{"a":[%s]}' % value)
        self.assertEqual(kb.strict_loads(b'{"n":1,"ok":true}'), {"n": 1, "ok": True})

    def test_strict_parser_reports_invalid_utf8_and_bad_json(self):
        for raw in (b'{"a":', b"\xff\xfe{}", None):
            with self.subTest(raw=raw), self.assertRaisesRegex(kb.ManifestError, "^M01:"):
                kb.strict_loads(raw)

    def test_invalid_top_level_and_unknown_fields(self):
        for raw in (None, 1, True, "text", [], {"run_id": "wrong-domain"}):
            with self.subTest(raw=raw):
                self.assertTrue(all(msg.startswith("M03:") for msg in kb.validate_manifest(raw)))
                self.assertTrue(kb.validate_manifest(raw))
        self.assertEqual(kb.validate_manifest(dict(manifest(), unknown=1)),
                         ["M03: unknown manifest field 'unknown'"])
        missing = manifest()
        del missing["deadline_at"]
        self.assertEqual(kb.validate_manifest(missing), ["M03: missing manifest field 'deadline_at'"])

    def test_nested_objects_are_strict(self):
        roles = dict(manifest()["roles"], spare=None)
        limits = dict(manifest()["limits"], spare=1)
        self.assertEqual(kb.validate_manifest(dict(manifest(), roles=roles)),
                         ["M07: unknown roles field 'spare'"])
        self.assertEqual(kb.validate_manifest(dict(manifest(), limits=limits)),
                         ["M08: unknown limits field 'spare'"])

    def test_recipe_and_review_constraints(self):
        errors = kb.validate_manifest(dict(manifest(), roles={"builder": "codex", "reviewer": "codex"}))
        self.assertEqual(errors, ["M07: reviewer must be a different adapter from builder"])
        errors = kb.validate_manifest(dict(manifest(), recipe_id="single-v1"))
        self.assertEqual(errors, ["M07: single-v1 requires a null reviewer"])

    def test_wrong_types_return_rule_coded_errors(self):
        for field, rule in (("mode", "M04"), ("policy_ref", "M05"), ("recipe_id", "M06"),
                            ("roles", "M07"), ("limits", "M08"), ("deadline_at", "M09")):
            for value in ([], {}, True, 7):
                with self.subTest(field=field, value=value):
                    errors = kb.validate_manifest(dict(manifest(), **{field: value}))
                    self.assertTrue(errors)
                    self.assertTrue(all(msg.startswith(rule + ":") for msg in errors))
        for value in (True, 1.0, 0, -1, []):
            limits = dict(manifest()["limits"], max_attempts_per_stage=value)
            self.assertEqual(kb.validate_manifest(dict(manifest(), limits=limits)),
                             ["M08: max_attempts_per_stage must be an integer >= 1"])

    def test_deadline_must_be_real_and_timezone_qualified(self):
        for value in ("2026-02-30T10:20:30Z", "2026-12-08T10:20:30", "2026-12-08T10:20:30+00:99"):
            with self.subTest(value=value):
                self.assertEqual(kb.validate_manifest(dict(manifest(), deadline_at=value)),
                                 ["M09: deadline_at must be null or a valid RFC 3339 timestamp"])


class SubmitTests(unittest.TestCase):
    def test_canonical_repeat_returns_the_original_job(self):
        with TemporaryDirectory() as root:
            first = kb.submit_manifest(root, json.dumps(manifest(), indent=2))
            second = kb.submit_manifest(root, json.dumps(manifest(), sort_keys=True))
            self.assertEqual(first, {"job_id": "job-000001", "deduplicated": False})
            self.assertEqual(second, {"job_id": "job-000001", "deduplicated": True})
            self.assertEqual(len(list((Path(root) / "jobs").iterdir())), 1)

    def test_conflicting_request_does_not_change_original(self):
        with TemporaryDirectory() as root:
            raw = json.dumps(manifest())
            kb.submit_manifest(root, raw)
            with self.assertRaisesRegex(kb.ManifestError, "^M10:"):
                kb.submit_manifest(root, json.dumps(dict(manifest(), job_id="job-000002")))
            self.assertTrue(kb.submit_manifest(root, raw)["deduplicated"])
            self.assertEqual(len(list((Path(root) / "jobs").iterdir())), 1)

    def test_parallel_identical_submissions_create_one_record(self):
        with TemporaryDirectory() as root, ThreadPoolExecutor(max_workers=4) as executor:
            raw = json.dumps(manifest())
            replies = list(executor.map(lambda _: kb.submit_manifest(root, raw), range(8)))
            self.assertEqual(sum(not reply["deduplicated"] for reply in replies), 1)
            self.assertEqual(len(list((Path(root) / "jobs").iterdir())), 1)

    def test_cli_output_and_invalid_exit(self):
        with TemporaryDirectory() as root:
            source = Path(root) / "request.json"
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            args = [sys.executable, "-B", str(ROOT / "orchestrator" / "kb.py"),
                    "--root", root, "submit", str(source)]
            first = subprocess.run(args, capture_output=True, check=True)
            second = subprocess.run(args, capture_output=True, check=True)
            self.assertFalse(json.loads(first.stdout)["deduplicated"])
            self.assertTrue(json.loads(second.stdout)["deduplicated"])
            source.write_text('{"input_ref":NaN}', encoding="utf-8")
            invalid = subprocess.run(args, capture_output=True)
            self.assertEqual(invalid.returncode, 2)
            self.assertTrue(invalid.stderr.startswith(b"M02:"))


class PassResult(unittest.TextTestResult):
    def addSuccess(self, test):
        super().addSuccess(test)
        print("PASS " + test.id().rsplit(".", 1)[-1])


if __name__ == "__main__":
    unittest.main(testRunner=unittest.TextTestRunner(verbosity=0, resultclass=PassResult))
