"""Offline O02 acceptance checks. All supervisor operations are test doubles."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_o01_manifest import PassResult, ROOT, kb, manifest


JOB_ID = manifest()["job_id"]
DIGEST = "sha256:" + "1" * 64
TIMING_KEYS = ("KB_EVAL_TIMEOUT_S", "KB_HALT_CONFIRM_TIMEOUT_S", "KB_NOW")
INACTIVE_JOBS = ("queued", "blocked(auth)", "quarantined(security_claim)", "promoted", "failed", "cancelled")


def cli(entry, root, *args, **overrides):
    env = {key: value for key, value in os.environ.items() if key.upper() not in TIMING_KEYS}
    env.update(overrides)
    return subprocess.run([sys.executable, "-I", "-B", str(entry), "--root", str(root), *map(str, args)],
                          capture_output=True, env=env)


class StateTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = kb.State(self.root / "state", now=kb.parse_timestamp("2026-12-10T01:09:08+01:00", "KB_NOW"))
        self.submit(manifest())

    def submit(self, obj):
        return kb.submit_manifest(self.state.root, json.dumps(obj))

    def job(self):
        return self.state.status()["jobs"][0]

    def plan(self, attempt_id="attempt-1"):
        self.state.plan_attempt(JOB_ID, attempt_id, "codex", DIGEST, DIGEST)

    def start(self, prepare, launch, attempt_id="attempt-1"):
        self.state.start_attempt(JOB_ID, attempt_id, "codex", DIGEST, DIGEST, prepare=prepare, launch=launch)

    def add_promotion(self, attempt_id="attempt-1"):
        with self.state.connection() as db:
            db.execute("INSERT INTO promotions VALUES (?, 'final#0', ?, ?)", (JOB_ID, DIGEST, attempt_id))

    def add_verification(self, attempt_id):
        with self.state.connection() as db:
            db.execute("INSERT INTO verifications VALUES "
                       "('0.1','verify-1',?,?,?,'1',?,'driver',?,'pass',2,2,1,'evidence-1')",
                       (JOB_ID, attempt_id, manifest()["evaluator_id"], DIGEST, DIGEST))

    def test_status_shape_and_idempotent_init(self):
        expected = {
            "halted": False,
            "jobs": [{
                "job_id": JOB_ID, "request_key": manifest()["request_key"], "status": "queued",
                "mode": "engineering", "roles": {"builder": "codex", "reviewer": "claude"},
                "evaluator_id": manifest()["evaluator_id"], "stage": "build", "round": 0,
                "attempts": [], "verifications": [], "promotions": [],
            }],
        }
        kb.State(self.state.root)
        self.assertEqual(self.state.status(), expected)
        self.assertTrue(self.submit(manifest())["deduplicated"])
        with self.state.connection() as db:
            self.assertEqual(db.execute("SELECT kind FROM events").fetchone()[0], "job_registered")
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 3)
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")

    def test_unique_job_id_even_for_concurrent_different_requests(self):
        def try_submit(i):
            try:
                return self.submit(dict(manifest(), job_id="other-job", request_key=f"new-{i}"))
            except kb.ManifestError as exc:
                return str(exc)

        with ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(try_submit, range(6)))
        self.assertEqual(results.count({"job_id": "other-job", "deduplicated": False}), 1)
        self.assertEqual(sum(isinstance(value, str) and value.startswith("M12:") for value in results), 5)
        self.assertEqual(len(self.state.status()["jobs"]), 2)
        self.assertEqual(len(list(self.state.registrations.iterdir())), 2)

    def test_import_existing_o01_file_once(self):
        old_root = self.root / "old"
        jobs = old_root / "jobs"
        jobs.mkdir(parents=True)
        original = kb.canonical_json(manifest())
        path = jobs / kb.manifest_name(manifest()["request_key"])
        path.write_bytes(original)
        imported = kb.State(old_root)
        self.assertEqual(imported.status()["jobs"][0]["job_id"], JOB_ID)
        self.assertTrue(kb.submit_manifest(old_root, original)["deduplicated"])
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaisesRegex(kb.ManifestError, "^M12:"):
            kb.submit_manifest(old_root, kb.canonical_json(dict(manifest(), request_key="other")))

    def test_conflicting_legacy_jobs_fail_import_atomically(self):
        old_root = self.root / "old"
        jobs = old_root / "jobs"
        jobs.mkdir(parents=True)
        entries = [dict(manifest(), request_key=key) for key in ("legacy-1", "legacy-2")]
        for obj in entries:
            (jobs / kb.manifest_name(obj["request_key"])).write_bytes(kb.canonical_json(obj))
        with self.assertRaisesRegex(kb.ManifestError, "^M12:"):
            kb.State(old_root)
        with closing(sqlite3.connect(old_root / "state.sqlite3")) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name = 'jobs'").fetchone())
        self.assertEqual(len(list(jobs.iterdir())), 2)

    def test_file_flush_rename_directory_flush_then_commit(self):
        obj = dict(manifest(), job_id="new-job", request_key="new-request")
        destination = self.state.registrations / kb.manifest_name("new-request")
        order = []
        actual_fsync, actual_replace = os.fsync, os.replace

        def fsync(fd):
            order.append("fsync")
            actual_fsync(fd)

        def replace(source, target):
            self.assertEqual(Path(source).read_bytes(), kb.canonical_json(obj))
            self.assertEqual(target, destination)
            order.append("rename")
            actual_replace(source, target)

        def sync_directory(directory):
            self.assertEqual(directory, destination.parent)
            self.assertTrue(destination.is_file())
            self.assertEqual(len(self.state.status()["jobs"]), 1)
            order.append("directory")

        with (patch.object(kb.os, "fsync", side_effect=fsync),
              patch.object(kb.os, "replace", side_effect=replace),
              patch.object(kb, "sync_directory", side_effect=sync_directory)):
            self.submit(obj)
        self.assertEqual(order, ["fsync", "rename", "directory"])
        self.assertEqual(len(self.state.status()["jobs"]), 2)

    def test_rename_followed_by_failed_sync_does_not_register(self):
        obj = dict(manifest(), job_id="new-job", request_key="new-request")
        with patch.object(kb, "sync_directory", side_effect=OSError("fsync failed")), self.assertRaises(OSError):
            self.submit(obj)
        reopened = kb.State(self.state.root)
        self.assertEqual(len(reopened.status()["jobs"]), 1)
        self.assertFalse(self.submit(obj)["deduplicated"])
        self.assertEqual(len(reopened.status()["jobs"]), 2)

    def test_prepare_and_launch_see_committed_intent(self):
        self.state.set_job_status(JOB_ID, "active")
        observed = []

        def observe(operation, attempt_id):
            with self.state.connection() as db:
                row = db.execute("SELECT * FROM attempts WHERE attempt_id = ?", (attempt_id,)).fetchone()
                self.assertEqual(row["status"], "planned")
                self.assertEqual(row["intent_committed_at"], "2026-12-10T00:09:08+00:00")
                self.assertEqual((row["configuration_hash"], row["input_hash"]), (DIGEST, DIGEST))
                self.assertEqual(db.execute("SELECT kind FROM events ORDER BY event_id DESC").fetchone()[0],
                                 "attempt_intent_committed")
            observed.append((operation, attempt_id))

        self.start(lambda aid: observe("prepare", aid), lambda aid: observe("launch", aid))
        self.assertEqual(observed, [("prepare", "attempt-1"), ("launch", "attempt-1")])
        self.assertEqual(self.job()["attempts"][0]["status"], "running")

    def test_rejected_intent_never_calls_supervisor(self):
        prepare, launch = Mock(), Mock()
        with self.assertRaises(kb.StateError):
            self.start(prepare, launch)
        self.state.set_job_status(JOB_ID, "active")
        self.plan()
        with self.assertRaisesRegex(kb.StateError, "attempt_id already exists"):
            self.start(prepare, launch)
        prepare.assert_not_called()
        launch.assert_not_called()

    def test_failed_intent_transaction_never_calls_supervisor(self):
        self.state.set_job_status(JOB_ID, "active")
        prepare, launch = Mock(), Mock()
        with patch.object(self.state, "append_event", side_effect=sqlite3.OperationalError("simulated write failure")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "simulated write failure"):
                self.start(prepare, launch)
        self.assertEqual(self.job()["attempts"], [])
        prepare.assert_not_called()
        launch.assert_not_called()

    def test_supervisor_exception_leaves_planned_for_recovery(self):
        self.state.set_job_status(JOB_ID, "active")
        for name in ("prepare", "launch"):
            operations = {"prepare": Mock(), "launch": Mock()}
            operations[name].side_effect = OSError(name)
            with self.subTest(operation=name), self.assertRaisesRegex(OSError, name):
                self.start(**operations, attempt_id=name)
            if name == "prepare":
                operations["launch"].assert_not_called()
        self.assertEqual([a["status"] for a in kb.State(self.state.root).status()["jobs"][0]["attempts"]],
                         ["planned", "planned"])

    def test_attempt_matrix_accepts_only_spec_edges(self):
        self.state.set_job_status(JOB_ID, "active")
        self.plan()
        statuses = ("planned", "running", "exited", "collected", "uncertain", "infra_error", "cancelled")
        allowed = {
            ("planned", "running"), ("running", "exited"), ("exited", "collected"),
            ("planned", "uncertain"), ("planned", "infra_error"), ("planned", "cancelled"),
            ("running", "uncertain"), ("running", "infra_error"), ("running", "cancelled"),
            ("exited", "uncertain"), ("exited", "infra_error"), ("exited", "cancelled"),
        }
        for previous in statuses:
            for current in statuses:
                with self.subTest(previous=previous, current=current):
                    with self.state.connection() as db:
                        db.execute("UPDATE attempts SET status = ?", (previous,))
                    if (previous, current) in allowed:
                        self.state.advance_attempt("attempt-1", current)
                        self.assertEqual(self.job()["attempts"][0]["status"], current)
                    else:
                        with self.assertRaisesRegex(kb.StateError, "illegal attempt transition"):
                            self.state.advance_attempt("attempt-1", current)
                        self.assertEqual(self.job()["attempts"][0]["status"], previous)

    def test_job_status_matrix_accepts_only_lifecycle_edges(self):
        self.state.set_job_status(JOB_ID, "active")
        self.plan()
        self.add_verification("attempt-1")
        self.add_promotion()
        statuses = ("queued", "active", "promoted", "failed", "cancelled",
                    "blocked(auth)", "quarantined(security_claim)")
        allowed = {
            ("queued", "active"), ("queued", "blocked(auth)"), ("queued", "cancelled"),
            ("active", "promoted"), ("active", "failed"), ("active", "cancelled"),
            ("active", "blocked(auth)"), ("active", "quarantined(security_claim)"),
            ("blocked(auth)", "active"), ("blocked(auth)", "cancelled"),
        }
        for previous in statuses:
            for current in statuses:
                with self.subTest(previous=previous, current=current):
                    with self.state.connection() as db:
                        db.execute("UPDATE jobs SET status = ?, stage = 'promote'", (previous,))
                    if (previous, current) in allowed:
                        self.state.set_job_status(JOB_ID, current)
                        self.assertEqual(self.job()["status"], current)
                    else:
                        with self.assertRaisesRegex(kb.StateError, "illegal job transition"):
                            self.state.set_job_status(JOB_ID, current)

    def test_adr003_job_reasons_and_recovery(self):
        valid = (
            "blocked(auth)", "blocked(quota_exhausted)", "blocked(policy_denied)", "blocked(deadline_guard)",
            "blocked(unresolved_defect)", "blocked(reviewer_conflict)", "blocked(review_limit)",
            "quarantined(security_alert)", "quarantined(security_claim)", "quarantined(integrity)",
            "quarantined(logic_error)",
        )
        self.state.set_job_status(JOB_ID, "active")
        self.plan()
        for status in valid:
            with self.state.connection() as db:
                db.execute("UPDATE jobs SET status = 'active'")
            self.state.set_job_status(JOB_ID, status)
            self.assertEqual(self.job()["status"], status)
        for status in (None, True, [], {}, "blocked", "blocked()", "blocked(AUTH)", "blocked(auth) ",
                       "blocked(integrity)", "quarantined", "quarantined(auth)", "quarantined(unknown)"):
            with self.subTest(status=status), self.assertRaisesRegex(kb.StateError, "invalid job status"):
                self.state.set_job_status(JOB_ID, status)
        with self.state.connection() as db:
            db.execute("UPDATE jobs SET status = 'promoted'")
        with self.assertRaises(kb.StateError):
            self.state.set_job_status(JOB_ID, "quarantined(integrity)")
        self.add_promotion()
        self.state.set_job_status(JOB_ID, "quarantined(integrity)")
        self.assertEqual(self.job()["status"], "quarantined(integrity)")

    def test_recovery_cannot_quarantine_queued_or_already_quarantined(self):
        self.state.set_job_status(JOB_ID, "active")
        self.plan()
        self.add_promotion()
        # Seed an existing promotion to exercise the recovery guard in isolation.
        for previous in ("queued", "quarantined(security_claim)", "quarantined(integrity)"):
            for current in ("quarantined(integrity)", "quarantined(logic_error)"):
                with self.subTest(previous=previous, current=current):
                    with self.state.connection() as db:
                        db.execute("UPDATE jobs SET status = ?", (previous,))
                    with self.assertRaisesRegex(kb.StateError, "illegal job transition"):
                        self.state.set_job_status(JOB_ID, current)
                    self.assertEqual(self.job()["status"], previous)

    def test_only_active_jobs_can_advance_stage(self):
        for status in INACTIVE_JOBS:
            with self.subTest(status=status):
                with self.state.connection() as db:
                    db.execute("UPDATE jobs SET status = ?, stage = 'build'", (status,))
                with self.assertRaisesRegex(kb.StateError, "illegal stage transition"):
                    self.state.advance_stage(JOB_ID, "verify")
                self.assertEqual(self.job()["stage"], "build")

    def test_only_active_jobs_can_plan_attempt(self):
        for index, status in enumerate(INACTIVE_JOBS, start=1):
            with self.subTest(status=status):
                with self.state.connection() as db:
                    db.execute("UPDATE jobs SET status = ?", (status,))
                with self.assertRaisesRegex(kb.StateError, "not in an active attempt stage"):
                    self.plan(f"attempt-{index}")
                self.assertEqual(self.job()["attempts"], [])

    def test_committed_promotion_cannot_promote_before_promote_stage(self):
        self.state.set_job_status(JOB_ID, "active")
        self.plan()
        self.add_verification("attempt-1")
        self.add_promotion()
        for stage in ("build", "verify", "review", "fix"):
            with self.subTest(stage=stage):
                with self.state.connection() as db:
                    db.execute("UPDATE jobs SET status = 'active', stage = ?", (stage,))
                with self.assertRaisesRegex(kb.StateError, "promotion requires"):
                    self.state.set_job_status(JOB_ID, "promoted")
                self.assertEqual(self.job()["status"], "active")

    def test_recipe_stage_matrices_and_review_rounds(self):
        stages = ("build", "verify", "review", "fix", "promote")
        for recipe, edges in (
            ("single-v1", {("build", "verify"), ("verify", "promote")}),
            ("build-review-verify-v1", {("build", "verify"), ("verify", "review"),
                                       ("review", "fix"), ("review", "promote"), ("fix", "verify")}),
        ):
            reviewer = None if recipe == "single-v1" else "claude"
            self.submit(dict(manifest(), job_id=recipe, request_key=recipe, recipe_id=recipe,
                             roles={"builder": "codex", "reviewer": reviewer}))
            self.state.set_job_status(recipe, "active")
            for previous in stages:
                for current in stages:
                    with self.subTest(recipe=recipe, previous=previous, current=current):
                        with self.state.connection() as db:
                            db.execute("UPDATE jobs SET stage = ?, round = 0 WHERE job_id = ?", (previous, recipe))
                        if (previous, current) in edges:
                            self.state.advance_stage(recipe, current)
                            with self.state.connection() as db:
                                row = self.state.job(db, recipe)
                                self.assertEqual((row["stage"], row["round"]), (current, int(current == "fix")))
                        else:
                            with self.assertRaisesRegex(kb.StateError, "illegal stage transition"):
                                self.state.advance_stage(recipe, current)
        self.state.set_job_status(JOB_ID, "active")
        with self.state.connection() as db:
            db.execute("UPDATE jobs SET stage = 'review', round = 2 WHERE job_id = ?", (JOB_ID,))
        with self.assertRaisesRegex(kb.StateError, "round limit"):
            self.state.advance_stage(JOB_ID, "fix")

    def test_status_orders_attempts_and_exposes_bound_records(self):
        self.state.set_job_status(JOB_ID, "active")
        self.start(Mock(), Mock(), attempt_id="z-builder")
        self.state.advance_attempt("z-builder", "exited")
        self.state.advance_attempt("z-builder", "collected", claim_status="valid")
        self.state.advance_stage(JOB_ID, "verify")
        with self.assertRaises(kb.StateError):
            self.plan("unexpected-verify-agent")
        self.state.advance_stage(JOB_ID, "review")
        self.state.plan_attempt(JOB_ID, "a-reviewer", "claude", DIGEST, DIGEST)
        self.state.advance_attempt("a-reviewer", "infra_error", failure_category="infra_crash")
        self.state.advance_stage(JOB_ID, "promote")
        with self.assertRaisesRegex(kb.StateError, "promotion requires"):
            self.state.set_job_status(JOB_ID, "promoted")
        self.add_verification("z-builder")
        self.add_promotion(attempt_id="z-builder")
        self.state.set_job_status(JOB_ID, "promoted")
        job = self.job()
        self.assertEqual(job["attempts"], [
            {"attempt_id": "z-builder", "attempt_no": 1, "stage": "build", "role": "builder",
             "adapter_id": "codex", "status": "collected", "claim_status": "valid", "failure_category": None},
            {"attempt_id": "a-reviewer", "attempt_no": 2, "stage": "review", "role": "reviewer",
             "adapter_id": "claude", "status": "infra_error", "claim_status": None, "failure_category": "infra_crash"},
        ])
        self.assertEqual(job["verifications"], [{"verification_id": "verify-1", "attempt_id": "z-builder",
                         "evaluator_id": manifest()["evaluator_id"], "status": "pass", "artifact_hash": DIGEST,
                         "checks_total": 2, "checks_passed": 2}])
        self.assertEqual(job["promotions"], [{"slot": "final#0", "artifact_hash": DIGEST, "attempt_id": "z-builder"}])
        with self.assertRaises(sqlite3.IntegrityError):
            self.add_promotion(attempt_id="z-builder")
        other = dict(manifest(), job_id="other-job", request_key="other-request")
        self.submit(other)
        with self.assertRaises(sqlite3.IntegrityError), self.state.connection() as db:
            db.execute("INSERT INTO promotions VALUES ('other-job','final#0',?,'z-builder')", (DIGEST,))

    def test_verifications_are_append_only_on_independent_connection(self):
        self.state.set_job_status(JOB_ID, "active")
        self.start(Mock(), Mock())
        self.state.advance_attempt("attempt-1", "exited")
        self.state.advance_attempt("attempt-1", "collected")
        self.add_verification("attempt-1")
        with closing(sqlite3.connect(self.state.database)) as db:
            original = db.execute("SELECT rowid, * FROM verifications").fetchall()
            operations = (
                "UPDATE verifications SET evidence_ref = 'rewrite'",
                "DELETE FROM verifications",
                "INSERT OR REPLACE INTO verifications SELECT * FROM verifications",
                "INSERT OR REPLACE INTO verifications(rowid, schema_version, verification_id, job_id, "
                "attempt_id, evaluator_id, evaluator_version, evaluator_hash, sandbox_profile_id, artifact_hash, "
                "status, checks_total, checks_passed, duration_ms, evidence_ref) "
                "SELECT rowid, schema_version, 'new-key', job_id, attempt_id, evaluator_id, evaluator_version, "
                "evaluator_hash, sandbox_profile_id, artifact_hash, status, checks_total, checks_passed, "
                "duration_ms, evidence_ref FROM verifications",
            )
            for sql in operations:
                with self.subTest(sql=sql), self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    db.execute(sql)
            self.assertEqual(db.execute("SELECT rowid, * FROM verifications").fetchall(), original)

    def test_record_failure_once_after_exit_or_collection(self):
        self.state.set_job_status(JOB_ID, "active")
        for status, category in (("exited", "task_failure"), ("collected", "unclassified")):
            with self.subTest(status=status):
                self.start(Mock(), Mock(), attempt_id=status)
                self.state.advance_attempt(status, "exited")
                if status == "collected":
                    self.state.advance_attempt(status, "collected")
                self.state.record_attempt_failure(status, category)
                for duplicate in (category, "timeout"):
                    with self.assertRaisesRegex(kb.StateError, "already has a failure category"):
                        self.state.record_attempt_failure(status, duplicate)
                with self.state.connection() as db:
                    events = db.execute("SELECT job_id, detail FROM events WHERE kind = 'attempt_failure_recorded'")
                    matched = [(event["job_id"], json.loads(event["detail"])) for event in events]
                    self.assertEqual(matched.count((JOB_ID, {"attempt_id": status, "failure_category": category})), 1)
                    self.assertEqual(len(matched), 1 if status == "exited" else 2)
                self.assertEqual(self.job()["attempts"][-1]["status"], status)
                self.assertEqual(self.job()["attempts"][-1]["failure_category"], category)

    def test_record_failure_rejects_invalid_category_and_unfinished_attempt(self):
        self.state.set_job_status(JOB_ID, "active")
        self.plan()
        for status in ("planned", "running"):
            with self.subTest(status=status), self.assertRaisesRegex(kb.StateError, "must be exited or collected"):
                self.state.record_attempt_failure("attempt-1", "task_failure")
            if status == "planned":
                self.state.advance_attempt("attempt-1", "running")
        self.state.advance_attempt("attempt-1", "exited")
        for category in ("", "unknown", "Task_Failure", None, [], {}, True):
            with self.subTest(category=category), self.assertRaisesRegex(kb.StateError, "invalid failure_category"):
                self.state.record_attempt_failure("attempt-1", category)
        self.assertIsNone(self.job()["attempts"][0]["failure_category"])
        with self.state.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE kind = 'attempt_failure_recorded'")
                             .fetchone()[0], 0)

    def test_failure_and_events_are_preserved_after_retry(self):
        self.state.set_job_status(JOB_ID, "active")
        self.start(Mock(), Mock())
        self.state.advance_attempt("attempt-1", "exited", failure_category="task_failure")
        with self.assertRaisesRegex(kb.StateError, "already has a failure category"):
            self.state.record_attempt_failure("attempt-1", "unclassified")
        with self.assertRaisesRegex(kb.StateError, "already has a failure category"):
            self.state.advance_attempt("attempt-1", "collected", failure_category="unclassified")
        self.start(Mock(), Mock(), attempt_id="attempt-2")
        self.state.advance_attempt("attempt-2", "exited")
        self.state.advance_attempt("attempt-2", "collected")
        self.assertEqual([a["failure_category"] for a in self.job()["attempts"]], ["task_failure", None])
        with self.state.connection() as db:
            original = [tuple(row) for row in db.execute("SELECT * FROM events ORDER BY event_id")]
            self.assertEqual(len(original), 9)
            for sql in ("DELETE FROM events", "UPDATE events SET kind = 'rewrite'",
                        "INSERT OR REPLACE INTO events VALUES (1, NULL, 'rewrite', '{}')"):
                with self.subTest(sql=sql), self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    db.execute(sql)
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM events ORDER BY event_id")], original)

    def test_halt_observation_is_persisted_without_launching_anything(self):
        self.state.record_halt_status(False)
        status = kb.State(self.state.root).status()
        self.assertTrue(status["halted"])
        self.assertEqual(status["halt"], {"requested": True, "confirmed": False, "reason": "halt_unconfirmed"})
        self.state.record_halt_status(True)
        self.assertEqual(kb.State(self.state.root).status()["halt"], {"requested": True, "confirmed": True})


class InputAndDeliveryTests(unittest.TestCase):
    def test_strict_rfc3339_deadline_and_kb_now(self):
        valid = ("2026-12-10T09:00:00Z", "2024-02-29T23:59:59+23:59", "2026-12-10T09:00:00-01:30")
        invalid = ("2026-12-10T09:00:00.1Z", "2026-12-10T09:00:00.1234567Z", "2026-12-10T09:00:00",
                   "2026-12-10t09:00:00Z", "2026-12-10T09:00:00z", "2026-12-10 09:00:00Z",
                   "2026-02-29T09:00:00Z", "2026-12-10T24:00:00Z", "2026-12-10T09:00:00+24:00",
                   "2026-12-10T09:00:00+00:60", "2026-12-10T09:00:00+0000",
                   "2026-12-10T09:00:00Z\n", "0001-01-01T00:00:00+01:00", [], {}, 1, True)
        for value in valid:
            with self.subTest(value=value):
                self.assertEqual(kb.validate_manifest(dict(manifest(), deadline_at=value)), [])
                self.assertIsNotNone(kb.read_environment({"KB_NOW": value})["KB_NOW"].tzinfo)
        for value in invalid:
            with self.subTest(value=value):
                self.assertEqual(kb.validate_manifest(dict(manifest(), deadline_at=value)),
                                 ["M09: deadline_at must be null or a valid RFC 3339 timestamp"])
                with self.assertRaises(kb.ManifestError):
                    kb.read_environment({"KB_NOW": value})

    def test_unknown_local_offset_is_rejected(self):
        unknown = "2026-12-10T09:00:00-00:00"
        self.assertEqual(kb.validate_manifest(dict(manifest(), deadline_at=unknown)),
                         ["M09: deadline_at must be null or a valid RFC 3339 timestamp"])
        with self.assertRaisesRegex(kb.ManifestError, "KB_NOW:"):
            kb.read_environment({"KB_NOW": unknown})
        utc = "2026-12-10T09:00:00+00:00"
        self.assertEqual(kb.validate_manifest(dict(manifest(), deadline_at=utc)), [])
        self.assertEqual(kb.read_environment({"KB_NOW": utc})["KB_NOW"].isoformat(), utc)

    def test_timeout_environment_is_canonical_and_bounded(self):
        self.assertEqual(kb.read_environment({}),
                         {"KB_EVAL_TIMEOUT_S": 120, "KB_HALT_CONFIRM_TIMEOUT_S": 60, "KB_NOW": None})
        for key in TIMING_KEYS[:2]:
            for value in ("1", "300"):
                self.assertEqual(kb.read_environment({key: value})[key], int(value))
            for value in ("", "0", "01", "+1", "-1", " 1", "1\n", "1.0", "1e1", "301", "１２", "1" * 10000, 1):
                with self.subTest(key=key, value=str(value)[:20]), self.assertRaises(kb.ManifestError):
                    kb.read_environment({key: value})

    def test_invalid_input_cli_has_exit_2_without_state_or_traceback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "state"
            source = Path(tmp) / "manifest.json"
            entry = ROOT / "orchestrator" / "kb.py"
            for key in TIMING_KEYS:
                result = cli(entry, root, "init", **{key: "invalid"})
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(key.encode(), result.stderr)
                self.assertFalse(root.exists())
            for raw in (b"null", b"[]", b"{}", b"true", b"0", b'"string"', b'{"a":1,"a":2}', b'{"a":1e999}'):
                source.write_bytes(raw)
                result = cli(entry, root, "submit", source)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn(b"Traceback", result.stderr)
                self.assertFalse(root.exists())

    def test_deliverable_runs_from_isolated_root_as_o08_will(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            deliverable = base / "orch"
            packaged = deliverable / "kb.py"
            root = base / "root"
            subprocess.run([sys.executable, "-I", "-B", str(ROOT / "tools" / "package_orchestrator.py"),
                            str(deliverable)], cwd=base, check=True)
            self.assertEqual([path.name for path in deliverable.iterdir()], ["kb.py"])
            self.assertEqual(packaged.read_bytes(), (ROOT / "orchestrator" / "kb.py").read_bytes())
            source = base / "manifest.json"
            source.write_bytes(kb.canonical_json(manifest()))
            for args in (("init",), ("submit", source), ("status", "--json")):
                result = cli(packaged, root, *args)
                self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["jobs"][0]["job_id"], JOB_ID)


if __name__ == "__main__":
    unittest.main(testRunner=unittest.TextTestRunner(verbosity=0, resultclass=PassResult))
