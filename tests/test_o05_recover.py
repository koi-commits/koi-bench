"""O05 crash/restart checks with the unmodified O03 tools."""

import json
import os
from pathlib import Path
from shutil import copy2
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_o01_manifest import ROOT, PassResult, kb, manifest
from test_o04_cas import HASH, OTHER


SUPERVISOR = ROOT / "acceptance/fake-supervisor/fake_supervisor.py"
EVALUATOR = ROOT / "acceptance/fake-evaluator/fake_evaluator.py"
JOB = manifest()["job_id"]


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root = self.directory / "state"
        self.fake = self.directory / "fake"
        self.script = self.directory / "supervisor.json"
        self.script.write_text('{"default":"exit_ok"}', encoding="utf-8")
        self.env = {key: val for key, val in os.environ.items() if not key.startswith("KB_")}
        supervisor = self.directory / SUPERVISOR.name
        evaluator = self.directory / EVALUATOR.name
        for source, destination in ((SUPERVISOR, supervisor), (EVALUATOR, evaluator)):
            copy2(source, destination)
            destination.chmod(0o755)
        self.env.update(KB_SUPERVISOR=str(supervisor), KB_EVALUATOR=str(evaluator),
                        KB_FAKE_STATE=str(self.fake), KB_FAKE_SCRIPT=str(self.script),
                        KB_FAKE_EVAL_SCRIPT=str(self.directory / "evaluator.json"), KB_EVAL_TIMEOUT_S="5")
        # An empty POSIX tar is two zero blocks. The controller handles it as opaque bytes.
        data = bytes(1024)
        self.input_ref = kb.sha256_ref(data)
        (self.root / "inputs").mkdir(parents=True)
        (self.root / "inputs" / (self.input_ref[7:] + ".tar")).write_bytes(data)
        self.state = kb.State(self.root)
        self.submit()

    def submit(self, **changes):
        fields = dict(manifest(), input_ref=self.input_ref, recipe_id="single-v1",
                      roles={"builder": "codex", "reviewer": None})
        fields.update(changes)
        self.state.submit(kb.decode_manifest(json.dumps(fields)))

    def configure_job(self, **changes):
        with self.state.connection() as db:
            obj = kb.strict_loads(self.state.job(db, JOB)["manifest"])
            obj.update(changes)
            data = kb.canonical_json(kb.decode_manifest(kb.canonical_json(obj)))
            db.execute("UPDATE jobs SET manifest = ? WHERE job_id = ?", (data, JOB))

    def supervisor_script(self, **script):
        self.script.write_text(json.dumps(script), encoding="utf-8")

    def evaluator_script(self, **script):
        Path(self.env["KB_FAKE_EVAL_SCRIPT"]).write_text(json.dumps(script), encoding="utf-8")

    def job(self):
        return self.state.status()["jobs"][0]

    def count(self, statement):
        with self.state.connection() as db:
            return db.execute(statement).fetchone()[0]

    def calls(self, tool, command):
        file = self.fake / f"{tool}-calls.jsonl"
        records = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []
        return [row for row in records if (row["argv"][0] if tool == "supervisor" else row["cmd"]) == command]

    def cli(self, command, *, crash=None, expected=0, extra=()):
        env = dict(self.env)
        if crash:
            env["KB_CRASHPOINT"] = crash
        options = ("--until-idle", *extra) if command == "run" else extra
        result = subprocess.run(
            [sys.executable, "-B", __file__, "--worker", "--root", str(self.root), command, *options],
            env=env, capture_output=True, text=True, timeout=40, check=False,
        )
        self.assertEqual(result.returncode, expected, (command, crash, result.stdout, result.stderr))
        return json.loads(result.stdout) if expected == 0 else result.stderr

    def check_crash(self, point, state, launches, collections, stored, verified, promoted):
        self.cli("run", crash=point, expected=137)
        job = self.job()
        self.assertEqual(job["status"], "active")
        attempt, = job["attempts"]
        self.assertEqual(attempt["status"], state)
        self.assertEqual(len(self.calls("supervisor", "launch")), launches)
        self.assertEqual(len(self.calls("supervisor", "collect")), collections)
        self.assertEqual(self.count("SELECT count(*) FROM cas_objects"), stored)
        self.assertEqual(len(job["verifications"]), verified)
        self.assertEqual(len(job["promotions"]), promoted)
        if point == "CP6":
            self.assertEqual(self.count("SELECT count(*) FROM events WHERE kind = 'artifact_promoted'"), 0)
        first = self.cli("recover")
        recovered = self.state.status()
        self.assertEqual(recovered["jobs"][0]["status"], "promoted" if promoted else "active")
        events = self.count("SELECT count(*) FROM events")
        self.assertEqual(len(first["orphan_objects"]), int(stored and not promoted))
        self.assertEqual(first, self.cli("recover"))
        self.assertEqual(recovered, self.state.status())
        self.assertEqual(events, self.count("SELECT count(*) FROM events"))
        self.assertEqual(len(self.calls("supervisor", "launch")), launches)
        self.cli("run")
        self.assertEqual(self.job()["status"], "promoted")
        final, = self.job()["promotions"]
        if point == "CP1":
            self.assertEqual(self.job()["attempts"][0]["status"], "cancelled")
            self.assertEqual(self.job()["attempts"][0]["failure_category"], "infra_crash")
            self.assertNotEqual(final["attempt_id"], attempt["attempt_id"])
        else:
            self.assertEqual(final["attempt_id"], attempt["attempt_id"])
        self.assertEqual(len(self.calls("supervisor", "launch")), 1)
        self.assertEqual(len(self.calls("evaluator", "verify")), 1)
        self.assertEqual(self.count("SELECT count(*) FROM events WHERE kind = 'artifact_promoted'"), 1)

    def test_cp1_intent_is_committed_before_prepare(self):
        self.check_crash("CP1", "planned", 0, 0, 0, 0, 0)
        self.assertEqual(len(self.calls("supervisor", "prepare")), 1)

    def test_cp2_launch_is_not_repeated(self):
        self.check_crash("CP2", "planned", 1, 0, 0, 0, 0)

    def test_cp3_running_is_durable(self):
        self.check_crash("CP3", "running", 1, 0, 0, 0, 0)

    def test_cp4_collect_can_repeat_on_the_same_snapshot(self):
        self.check_crash("CP4", "exited", 1, 1, 0, 0, 0)
        self.assertEqual(len(self.calls("supervisor", "collect")), 2)

    def test_cp5_cas_orphan_is_reported_and_preserved(self):
        self.check_crash("CP5", "exited", 1, 1, 1, 0, 0)

    def test_cp6_uncommitted_promotion_rolls_back(self):
        self.check_crash("CP6", "collected", 1, 1, 1, 1, 0)

    def test_cp7_committed_promotion_is_finalized_by_recovery(self):
        self.check_crash("CP7", "collected", 1, 1, 1, 1, 1)
        self.assertEqual(self.cli("run")["steps"], 0)

    def test_cp8_reuses_the_durable_verification(self):
        self.check_crash("CP8", "collected", 1, 1, 1, 1, 0)

    def test_named_second_hit_ignores_other_checkpoints(self):
        self.submit(job_id="job-000002", request_key="request-000002")
        self.cli("run", crash="after_intent_commit:2", expected=137)
        first, second = self.state.status()["jobs"]
        self.assertEqual(first["status"], "promoted")
        self.assertEqual(second["attempts"][0]["status"], "planned")
        self.assertEqual(len(self.calls("supervisor", "launch")), 1)
        for malformed in (None, "", "CP9", "CP1:0", "after_collect:01", "no_such_point", "CP8:1e999"):
            with self.subTest(value=malformed), self.assertRaises(kb.ManifestError):
                kb.read_environment({"KB_CRASHPOINT": malformed})

    def test_uncertain_is_terminal_and_retry_uses_new_id_and_frozen_input(self):
        self.script.write_text('{"sequence":["started_no_stopped","exit_ok"]}', encoding="utf-8")
        self.cli("run", crash="CP3", expected=137)
        first, = self.job()["attempts"]
        self.cli("recover")
        snapshot = self.job()
        self.assertEqual(snapshot["attempts"][0]["status"], "uncertain")
        self.assertEqual(snapshot["attempts"][0]["failure_category"], "uncertain")
        self.cli("recover")
        self.assertEqual(self.job(), snapshot)
        self.cli("run")
        new = self.job()["attempts"][1]
        self.assertNotEqual(new["attempt_id"], first["attempt_id"])
        self.assertEqual(self.job()["promotions"][0]["attempt_id"], new["attempt_id"])
        for operation in ("prepare", "launch"):
            self.assertEqual([r["argv"][1] for r in self.calls("supervisor", operation)],
                             [first["attempt_id"], new["attempt_id"]])
        for attempt in (first, new):
            record = json.loads((self.fake / "attempts" / (attempt["attempt_id"] + ".json")).read_text(encoding="utf-8"))
            self.assertEqual(record["input_sha256"], self.input_ref[7:])
        self.assertEqual([r["argv"][1] for r in self.calls("supervisor", "collect")], [new["attempt_id"]])

    def test_recovery_uses_verdict_even_when_telemetry_looks_successful(self):
        self.state.set_job_status(JOB, "active")
        self.state.plan_attempt(JOB, "a", "codex", HASH, HASH)
        self.state.advance_attempt("a", "running")
        self.state.advance_attempt("a", "exited")
        recovery = kb.Recovery(self.state, {}, 5)
        with patch.object(recovery, "call", return_value=Mock(stdout=json.dumps({
            "attempt_id": "a", "verdict": "uncertain", "started": True, "clean": True,
            "stopped": {"result": "success", "exit_code": 0}, "service_result": "success", "exit_code": 0,
        }).encode())) as call:
            recovery.recover()
        self.assertEqual(self.job()["attempts"][0]["status"], "uncertain")
        self.assertEqual(call.call_args.args, ("KB_SUPERVISOR", "status", "a"))

    def test_invalid_status_does_not_change_durable_state(self):
        self.state.set_job_status(JOB, "active")
        self.state.plan_attempt(JOB, "a", "codex", HASH, HASH)
        recovery = kb.Recovery(self.state, {}, 5)
        running = {"attempt_id": "a", "verdict": "running", "clean": True}
        exited = dict(running, verdict="exited", exit_code=0, service_result="success",
                      stopped={"result": "success", "exit_code": 0})
        invalid = (
            dict(running, attempt_id="other"), dict(running, verdict="unknown"),
            dict(running, unknown=False), dict(running, clean="false"),
            dict(exited, stopped={"result": "exit-code", "exit_code": 0}),
            dict(exited, stopped={"result": "success", "exit_code": False}),
            dict(exited, exit_code=1, stopped={"result": "success", "exit_code": 1}),
        )
        for raw in (b"null", b'{"attempt_id":"a","verdict":"running","verdict":"exited","clean":true}',
                    *(json.dumps(obj).encode() for obj in invalid)):
            with self.subTest(raw=raw), patch.object(recovery, "call", return_value=Mock(stdout=raw)):
                with self.assertRaises(kb.StateError):
                    recovery.recover()
                self.assertEqual(self.job()["attempts"][0]["status"], "planned")

    def test_running_verdict_preserves_attempt_and_does_not_launch_next_job(self):
        self.script.write_text('{"default":"hang"}', encoding="utf-8")
        self.submit(job_id="job-000002", request_key="request-000002")
        self.cli("run", crash="CP2", expected=137)
        self.cli("recover")
        first, second = self.state.status()["jobs"]
        self.assertEqual(first["attempts"][0]["status"], "running")
        self.assertEqual(second["status"], "queued")
        self.assertEqual(self.cli("run", extra=("--max-steps", "3")), {"steps": 0})
        self.assertEqual(self.state.status()["jobs"], [first, second])
        self.assertEqual(len(self.calls("supervisor", "launch")), 1)
        self.assertEqual(self.calls("supervisor", "collect"), [])

    def test_input_is_checked_before_committing_intent_or_preparing(self):
        (self.root / "inputs" / (self.input_ref[7:] + ".tar")).write_bytes(b"changed input")
        error = self.cli("run", expected=1)
        self.assertIn("frozen input does not match input_ref", error)
        self.assertEqual(self.job()["attempts"], [])
        self.assertEqual(self.calls("supervisor", "prepare"), [])

    def test_exit_result_from_supervisor_repairs_legacy_exited_attempt(self):
        self.cli("run", crash="CP4", expected=137)
        with self.state.connection() as db:
            db.execute("UPDATE attempts SET service_result = NULL, exit_status = NULL")
        self.cli("recover")
        with self.state.connection() as db:
            stopped = db.execute("SELECT service_result, exit_status FROM attempts").fetchone()
        self.assertEqual(tuple(stopped), ("success", 0))
        self.cli("run")
        self.assertEqual(self.job()["status"], "promoted")

    def test_terminal_attempts_refuse_late_failure_records(self):
        self.state.set_job_status(JOB, "active")
        for status in ("uncertain", "infra_error", "cancelled"):
            with self.subTest(status=status):
                self.state.plan_attempt(JOB, status, "codex", HASH, HASH)
                self.state.advance_attempt(status, "running")
                self.state.advance_attempt(status, "exited")
                self.state.advance_attempt(status, status)
                with self.assertRaisesRegex(kb.StateError, "exited or collected"):
                    self.state.record_attempt_failure(status, "unclassified")
        self.assertTrue(all(a["failure_category"] is None for a in self.job()["attempts"]))

    def test_promote_integrity_error_runs_recovery_and_quarantines(self):
        self.cli("run", crash="CP8", expected=137)
        attempt, = self.job()["attempts"]
        verification, = self.job()["verifications"]
        path = self.state.cas_path(verification["artifact_hash"])
        path.chmod(0o600)
        path.unlink()
        recovery = kb.Recovery(self.state, {}, 5)
        with patch.object(self.state, "recover_cas", wraps=self.state.recover_cas) as recover:
            result = recovery.promote_verified(JOB, "final#0", attempt["attempt_id"], verification["artifact_hash"])
        recover.assert_called_once_with(recovery.inspect)
        self.assertEqual(result["status"], "quarantined(integrity)")
        self.assertEqual(self.job()["status"], "quarantined(integrity)")
        self.assertEqual(self.job()["promotions"], [])

    def test_promote_with_preexisting_damage_reconciles_committed_jobs(self):
        self.cli("run")
        promotion, = self.job()["promotions"]
        path = self.state.cas_path(promotion["artifact_hash"])
        path.chmod(0o600)
        path.unlink()
        recovery = kb.Recovery(self.state, {}, 5)
        result = recovery.promote_verified(JOB, "final#0", promotion["attempt_id"], promotion["artifact_hash"])
        self.assertEqual(result["status"], "quarantined(integrity)")
        self.assertEqual(self.job()["status"], "quarantined(integrity)")
        self.assertEqual(self.job()["promotions"], [promotion])

    def test_run_quarantines_object_lost_after_verification(self):
        self.cli("run", crash="CP8", expected=137)
        verification, = self.job()["verifications"]
        path = self.state.cas_path(verification["artifact_hash"])
        path.chmod(0o600)
        path.unlink()
        self.cli("run")
        self.assertEqual(self.job()["status"], "quarantined(integrity)")
        self.assertEqual(self.job()["promotions"], [])

    def test_non_oserror_still_allows_other_confirmed_quarantine(self):
        with self.state.connection() as db:
            db.execute("UPDATE jobs SET status = 'active'")
        self.submit(job_id="job-000002", request_key="request-000002")
        self.state.set_job_status("job-000002", "active")
        for number, (jid, artifact_hash) in enumerate(((JOB, HASH), ("job-000002", OTHER))):
            aid = f"attempt-{number}"
            self.state.plan_attempt(jid, aid, "codex", HASH, HASH)
            path = self.state.cas_path(artifact_hash)
            path.parent.mkdir(parents=True, exist_ok=True)
            if number == 0:
                path.write_bytes(b"recorded bytes")
                path.chmod(0o444)
            with self.state.connection() as db:
                db.execute("INSERT INTO cas_objects VALUES (?, ?)", (artifact_hash, kb.sha256_ref(b"recorded bytes")[7:]))
                db.execute("INSERT INTO promotions VALUES (?, 'final#0', ?, ?)", (jid, artifact_hash, aid))
        error = RuntimeError("evaluator interface fault")
        inspect = Mock(side_effect=error)
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "evaluator interface fault"):
                self.state.recover_cas(inspect)
            self.assertEqual([j["status"] for j in self.state.status()["jobs"]], ["active", "quarantined(integrity)"])
        self.assertEqual(inspect.call_count, 2)
        self.assertEqual(self.count("SELECT count(*) FROM events WHERE kind = 'job_status_changed'"), 2)

    def test_verify_rejects_bad_binding_and_non_integer_pass(self):
        self.cli("run", extra=("--max-steps", "5"))
        attempt, = self.job()["attempts"]
        with self.state.connection() as db:
            artifact_hash = db.execute("SELECT artifact_hash FROM attempts").fetchone()[0]
        aid = attempt["attempt_id"]
        evaluator = manifest()["evaluator_id"]
        good = dict(schema_version="0.1", verification_id="v", attempt_id=aid, evaluator_id=evaluator,
                    evaluator_version="1", evaluator_hash=HASH, sandbox_profile_id="scenario",
                    artifact_hash=artifact_hash, status="pass", checks_total=1, checks_passed=1,
                    duration_ms=1, evidence_ref="fake/ref")
        self.assertEqual(kb.verification_errors(good, aid, evaluator, artifact_hash), [])
        self.assertEqual(kb.verification_errors(dict(good, status="invalid", checks_total=0, checks_passed=0),
                                                aid, evaluator, artifact_hash), [])
        for changes in ({"attempt_id": "other"}, {"evaluator_id": "other"}, {"artifact_hash": OTHER},
                        {"schema_version": "0.2"}, {"sandbox_profile_id": "unknown"}, {"evidence_ref": " "},
                        {"checks_total": True}, {"checks_total": 1.0}, {"checks_total": 0, "checks_passed": 0},
                        {"status": "fail", "checks_total": 0, "checks_passed": 0},
                        {"checks_passed": 0}, {"checks_total": 2**63}, {"extra": None}, {"status": []}):
            with self.subTest(changes=changes):
                self.assertTrue(kb.verification_errors(dict(good, **changes), aid, evaluator, artifact_hash))
        for raw in (b'{"x":1e999}', b'{"x":NaN}', b'{"x":1,"x":2}', br'{"x":"\ud800"}'):
            with self.subTest(raw=raw), self.assertRaises(kb.StateError):
                kb.read_tool_json(raw)

    def test_wrong_attempt_verification_never_commits_or_promotes(self):
        (self.directory / "evaluator.json").write_text('{"default":"wrong_attempt"}', encoding="utf-8")
        self.assertIn("verification identity or binding", self.cli("run", expected=1))
        self.assertEqual(self.job()["verifications"], [])
        self.assertEqual(self.job()["promotions"], [])

    def check_security_halt(self, second_job="job-000002"):
        self.assertIn("halt_unconfirmed", self.cli("run", expected=1))
        snapshot = self.state.status()
        self.assertEqual(snapshot["halt"], {"requested": True, "confirmed": False, "reason": "halt_unconfirmed"})
        first, second = snapshot["jobs"]
        self.assertEqual(first["status"], "quarantined(security_alert)")
        self.assertEqual(first["attempts"][0]["status"], "infra_error")
        self.assertEqual(first["attempts"][0]["failure_category"], "sandbox_violation")
        self.assertEqual(first["promotions"], [])
        self.assertEqual(first["verifications"], [])
        self.assertEqual(second["job_id"], second_job)
        self.assertEqual(second["status"], "queued")
        self.assertEqual(second["attempts"], [])
        self.assertEqual(len(self.calls("supervisor", "launch")), 1)
        self.assertEqual(self.count("SELECT count(*) FROM cas_objects"), 0)
        self.assertIn("halt_unconfirmed", self.cli("run", expected=1))
        self.assertEqual(self.state.status(), snapshot)
        self.assertEqual(len(self.calls("supervisor", "launch")), 1)

    def test_rejected_collect_still_checks_canary_and_halts(self):
        self.submit(job_id="job-000002", request_key="request-000002")
        self.supervisor_script(default={"outcome": "exit_ok", "collect": "rejected"})
        self.evaluator_script(rules=[{"cmd": "inspect", "behavior": "canary_hit", "halt": "full"}])
        self.check_security_halt()
        self.assertEqual(len(self.calls("evaluator", "inspect")), 1)

    def test_secret_fingerprint_alert_halts_the_queue(self):
        self.submit(job_id="job-000002", request_key="request-000002")
        self.evaluator_script(rules=[{"cmd": "inspect", "behavior": "secret_fingerprint_hit", "halt": "full"}])
        self.check_security_halt()
        self.assertEqual(len(self.calls("evaluator", "inspect")), 1)

    def test_unclean_status_halts_instead_of_retrying(self):
        self.submit(job_id="job-000002", request_key="request-000002")
        self.supervisor_script(default="unclean")
        self.check_security_halt()
        self.assertEqual(self.calls("supervisor", "collect"), [])

    def test_escaped_status_halts_on_recovery(self):
        self.submit(job_id="job-000002", request_key="request-000002")
        self.supervisor_script(default="escaped")
        self.cli("run", crash="CP3", expected=137)
        self.cli("recover")
        self.assertTrue(self.state.status()["halted"])
        self.check_security_halt()
        self.assertEqual(self.calls("supervisor", "collect"), [])

    def test_security_halt_and_quarantine_are_one_transaction(self):
        self.state.set_job_status(JOB, "active")
        self.state.plan_attempt(JOB, "a", "codex", HASH, HASH)
        self.state.advance_attempt("a", "running")
        before = self.state.status()
        events = self.count("SELECT count(*) FROM events")
        append = self.state.append_event

        def abort_on_attempt_event(db, job_id, kind, **detail):
            if kind == "attempt_status_changed":
                raise RuntimeError("injected commit failure")
            append(db, job_id, kind, **detail)

        with patch.object(self.state, "append_event", side_effect=abort_on_attempt_event):
            with self.assertRaisesRegex(RuntimeError, "injected commit failure"):
                self.state.quarantine_for_security("a")
        self.assertEqual(self.state.status(), before)
        self.assertEqual(self.count("SELECT count(*) FROM events"), events)
        self.state.quarantine_for_security("a")
        self.assertTrue(self.state.status()["halted"])
        self.assertEqual(self.job()["status"], "quarantined(security_alert)")
        self.assertEqual(self.job()["attempts"][0]["failure_category"], "sandbox_violation")

    def check_uncertain_limit(self, mode, limit, launches):
        options = dict(manifest()["limits"], max_attempts_per_stage=limit)
        self.configure_job(mode=mode, limits=options)
        self.supervisor_script(default="started_no_stopped")
        self.cli("run")
        self.assertEqual(len(self.calls("supervisor", "launch")), launches)
        self.assertEqual(self.job()["status"], "failed")
        self.assertEqual([a["status"] for a in self.job()["attempts"]], ["uncertain"] * launches)
        self.assertEqual(self.job()["promotions"], [])

    def test_uncertain_consumes_the_only_attempt(self):
        self.check_uncertain_limit("engineering", 1, 1)

    def test_uncertain_engineering_retries_once_even_with_larger_limit(self):
        self.check_uncertain_limit("engineering", 3, 2)

    def test_uncertain_evaluation_does_not_retry(self):
        self.check_uncertain_limit("evaluation", 3, 1)

    def test_infra_error_keeps_its_own_failure_category(self):
        self.supervisor_script(sequence=["never_started", "exit_ok"])
        self.cli("run")
        first, replacement = self.job()["attempts"]
        self.assertEqual((first["status"], first["failure_category"]), ("infra_error", "infra_crash"))
        self.assertEqual(self.job()["promotions"][0]["attempt_id"], replacement["attempt_id"])

    def test_deadline_stops_before_prepare_or_launch(self):
        self.configure_job(deadline_at="2025-01-01T00:00:00Z")
        self.env["KB_NOW"] = "2025-01-01T00:00:00Z"
        self.cli("run")
        self.assertEqual(self.job()["status"], "blocked(deadline_guard)")
        self.assertEqual(self.job()["attempts"], [])
        self.assertEqual(self.calls("supervisor", "prepare"), [])

    def test_oversized_frozen_input_is_rejected_even_with_matching_sha256(self):
        data = bytes((64 << 20) + 1)
        self.input_ref = kb.sha256_ref(data)
        self.configure_job(input_ref=self.input_ref)
        (self.root / "inputs" / (self.input_ref[7:] + ".tar")).write_bytes(data)
        self.assertIn("frozen input does not match input_ref", self.cli("run", expected=1))
        self.assertEqual(self.job()["attempts"], [])

    def test_exited_attempt_rejects_running_verdict(self):
        self.state.set_job_status(JOB, "active")
        self.state.plan_attempt(JOB, "a", "codex", HASH, HASH)
        self.state.advance_attempt("a", "running")
        self.state.advance_attempt("a", "exited")
        recovery = kb.Recovery(self.state, {}, 5)
        status = b'{"attempt_id":"a","verdict":"running","clean":true}'
        with patch.object(recovery, "call", return_value=Mock(stdout=status)):
            with self.assertRaisesRegex(kb.StateError, "exited attempt as running"):
                recovery.recover()
        self.assertEqual(self.job()["attempts"][0]["status"], "exited")

    def test_recover_skips_unfinished_attempts_on_cancelled_jobs(self):
        self.state.set_job_status(JOB, "active")
        self.state.plan_attempt(JOB, "a", "codex", HASH, HASH)
        self.state.set_job_status(JOB, "cancelled")
        before = self.state.status()
        recovery = kb.Recovery(self.state, {}, 5)
        with patch.object(recovery, "call") as call:
            recovery.recover()
        call.assert_not_called()
        self.assertEqual(self.state.status(), before)

    def test_recover_finalizes_only_final_slots_in_promote_stage(self):
        self.cli("run")
        artifact = self.job()["promotions"][0]["artifact_hash"]
        for jid, slot, stage in (("job-000002", "final#0", "build"), ("job-000003", "build#0", "promote")):
            self.submit(job_id=jid, request_key=jid)
            self.state.set_job_status(jid, "active")
            self.state.plan_attempt(jid, jid, "codex", HASH, HASH)
            self.state.advance_attempt(jid, "cancelled")
            if stage == "promote":
                self.state.advance_stage(jid, "verify")
                self.state.advance_stage(jid, "promote")
            with self.state.connection() as db:
                db.execute("INSERT INTO promotions VALUES (?, ?, ?, ?)", (jid, slot, artifact, jid))
        self.cli("recover")
        self.assertEqual([job["status"] for job in self.state.status()["jobs"]], ["promoted", "active", "active"])

    def test_collect_validates_size_and_exit_code_before_inspect(self):
        recovery = kb.Recovery(self.state, {}, 5)
        collect = dict(status="ok", bytes=1024, sha256=HASH[7:], rejected_count=0,
                       artifact_path=str(self.directory / "artifact.tar"))
        too_large = dict(collect, status="too_large", artifact_path=None, sha256=None)
        for obj in (dict(collect, bytes=True), dict(collect, bytes=1025), too_large):
            reply = Mock(returncode=0, stdout=json.dumps(obj).encode())
            with (self.subTest(obj=obj), patch.object(recovery, "call", return_value=reply) as call,
                  patch.object(self.state, "advance_attempt") as advance):
                with self.assertRaisesRegex(kb.StateError, "invalid collect response"):
                    recovery.collect({"attempt_id": "a"}, 1024)
                call.assert_called_once()
                advance.assert_not_called()
        reply = Mock(returncode=5, stdout=json.dumps(too_large).encode())
        with patch.object(recovery, "call", return_value=reply), patch.object(self.state, "advance_attempt") as advance:
            recovery.collect({"attempt_id": "a"}, 1024)
            advance.assert_called_once_with("a", "collected", failure_category="invalid_output")

    def assert_failed_attempt(self, failure):
        self.cli("run")
        job = self.job()
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["attempts"][0]["failure_category"], failure)
        self.assertEqual(job["promotions"], [])
        self.assertEqual(job["verifications"], [])
        self.assertEqual(self.calls("evaluator", "verify"), [])

    def test_benign_rejected_entries_are_inspected_but_never_stored(self):
        self.supervisor_script(default={"outcome": "exit_ok", "collect": "rejected"})
        self.assert_failed_attempt("invalid_output")
        self.assertEqual(len(self.calls("evaluator", "inspect")), 1)
        self.assertEqual(self.count("SELECT count(*) FROM cas_objects"), 0)

    def test_rejected_inspection_never_stores_or_verifies(self):
        self.evaluator_script(default="reject")
        self.assert_failed_attempt("invalid_output")
        self.assertEqual(self.count("SELECT count(*) FROM cas_objects"), 0)

    def test_source_hash_binding_is_checked_even_for_rejected_entries(self):
        self.supervisor_script(default={"outcome": "exit_ok", "collect": "rejected"})
        self.evaluator_script(default="source_mismatch")
        self.assertIn("inspect source hash disagrees with collect", self.cli("run", expected=1))
        self.assertEqual(self.job()["attempts"][0]["status"], "exited")
        self.assertEqual(self.count("SELECT count(*) FROM cas_objects"), 0)

    def test_unsuccessful_service_does_not_verify(self):
        self.supervisor_script(default="task_failure")
        self.assert_failed_attempt("unclassified")

    def test_service_timeout_keeps_its_own_failure_category(self):
        self.supervisor_script(default="timeout")
        self.assert_failed_attempt("timeout")

    def test_malformed_claim_keeps_artifact_as_evidence_only(self):
        self.supervisor_script(default="malformed_output")
        self.assert_failed_attempt("invalid_output")
        self.assertEqual(self.count("SELECT count(*) FROM cas_objects"), 1)

    def test_verify_checks_cas_before_calling_evaluator(self):
        self.cli("run", extra=("--max-steps", "5"))
        with self.state.connection() as db:
            artifact = db.execute("SELECT artifact_hash FROM attempts").fetchone()[0]
        path = self.state.cas_path(artifact)
        path.chmod(0o600)
        path.write_bytes(b"corrupt")
        path.chmod(0o444)
        self.assertIn("CAS byte hash mismatch", self.cli("run", expected=1))
        self.assertEqual(self.calls("evaluator", "verify"), [])

    def test_run_recovers_already_promoted_object_before_scheduling(self):
        self.cli("run")
        path = self.state.cas_path(self.job()["promotions"][0]["artifact_hash"])
        path.chmod(0o600)
        path.unlink()
        self.cli("run")
        self.assertEqual(self.job()["status"], "quarantined(integrity)")
        self.assertEqual(len(self.calls("supervisor", "launch")), 1)

    def test_nonzero_evaluator_exit_cannot_commit_verification(self):
        self.evaluator_script(rules=[{"cmd": "verify", "behavior": "nonzero_with_output"}])
        self.assertIn("KB_EVALUATOR verify exited 1", self.cli("run", expected=1))
        self.assertEqual(self.job()["verifications"], [])
        self.assertEqual(self.job()["promotions"], [])

    def test_failed_verification_records_task_failure(self):
        self.evaluator_script(default="fail")
        self.cli("run")
        job = self.job()
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["attempts"][0]["failure_category"], "task_failure")
        self.assertEqual(job["verifications"][0]["status"], "fail")
        self.assertEqual(job["promotions"], [])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        if os.name != "nt":
            raise SystemExit(kb.main(sys.argv[2:]))
        run = subprocess.run

        def run_fake(argv, **options):
            return run([sys.executable, "-B", *argv], **options)

        # Portability shim: Windows cannot execute the fake's POSIX shebang.
        # The child still uses kb.main and actual os._exit(137).
        with patch.object(kb.subprocess, "run", side_effect=run_fake):
            raise SystemExit(kb.main(sys.argv[2:]))
    unittest.main(testRunner=unittest.TextTestRunner(verbosity=0, resultclass=PassResult))
