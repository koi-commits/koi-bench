"""Offline O04 checks. Artifact bytes are opaque to the orchestrator."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_o01_manifest import PassResult, kb, manifest


JOB = manifest()["job_id"]
EVALUATOR = manifest()["evaluator_id"]
HASH = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64


def sha(data):
    return hashlib.sha256(data).hexdigest()


class CasTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.state = kb.State(self.tmp / "state")
        kb.submit_manifest(self.state.root, json.dumps(manifest()))
        self.state.set_job_status(JOB, "active")

    def replies(self, artifact_hash=HASH):
        original = self.tmp / "original"
        repack = self.tmp / "repack"
        original.write_bytes(b"raw archive bytes")
        repack.write_bytes(("opaque repack " + artifact_hash).encode())
        collect = {"status": "ok", "bytes": original.stat().st_size, "sha256": sha(original.read_bytes()),
                   "rejected_count": 0, "artifact_path": str(original)}
        inspected = {"ok": True, "reasons": [], "source_sha256": collect["sha256"], "canonical_hash": artifact_hash,
                     "repacked_sha256": sha(repack.read_bytes()), "repacked_path": str(repack),
                     "claim_status": "valid", "claim": {"summary": "opaque"}, "findings_status": "absent",
                     "security_alerts": []}
        return collect, inspected

    def save(self, artifact_hash=HASH):
        collect, inspected = self.replies(artifact_hash)
        return self.state.store_cas(collect, json.dumps(inspected))

    def accept(self, attempt_id="attempt-1", artifact_hash=HASH, **changes):
        self.state.start_attempt(JOB, attempt_id, "codex", HASH, HASH, prepare=Mock(), launch=Mock())
        self.state.advance_attempt(attempt_id, "exited")
        self.state.advance_attempt(attempt_id, "collected", claim_status=changes.get("claim_status", "valid"))
        # O06 supplies the production write path for these §4.3 fields.
        with self.state.connection() as db:
            db.execute("UPDATE attempts SET service_result = ?, artifact_hash = ? WHERE attempt_id = ?",
                       (changes.get("service_result", "success"), artifact_hash, attempt_id))

    def verify(self, verification_id="v1", attempt_id="attempt-1", artifact_hash=HASH,
               evaluator_id=EVALUATOR, status="pass"):
        with self.state.connection() as db:
            db.execute("INSERT INTO verifications VALUES "
                       "('0.1',?,?,?,?,'1',?,'driver',?,?,2,2,1,'evidence-1')",
                       (verification_id, JOB, attempt_id, evaluator_id, HASH, artifact_hash, status))

    def promote(self, slot="final#0", attempt_id="attempt-1", artifact_hash=HASH):
        return self.state.promote(JOB, slot, attempt_id, artifact_hash)

    def record_promoted(self):
        self.save()
        self.accept()
        self.verify()
        self.promote()

    def reinspect(self, path, artifact_hash=HASH, **changes):
        _, data = self.replies(artifact_hash)
        data.update(source_sha256=sha(path.read_bytes()), claim_status="absent", claim=None)
        data.update(changes)
        return json.dumps(data)

    def test_o02_schema_upgrade_preserves_existing_job(self):
        self.accept()
        previous = self.state.status()
        with self.state.connection() as db:
            db.execute("DROP TABLE cas_objects")
            db.execute("PRAGMA user_version = 1")
        self.state = kb.State(self.state.root)
        self.assertEqual(self.state.status(), previous)
        self.assertEqual(self.save(), HASH)
        with self.state.connection() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_rename_and_dir_fsync_precede_registration_and_promotion(self):
        collect, inspected = self.replies()
        path = self.state.cas_path(HASH)
        self.assertEqual(path.relative_to(self.state.root).as_posix(), f"cas/sha256/aa/{'a' * 64}")
        order = []
        actual_fsync, actual_replace = os.fsync, os.replace

        def fsync(fd):
            order.append("file fsync")
            actual_fsync(fd)

        def replace(source, destination):
            self.assertEqual(Path(source).read_bytes(), Path(inspected["repacked_path"]).read_bytes())
            order.append("rename")
            actual_replace(source, destination)

        def sync_dir(directory):
            self.assertTrue(path.exists())
            with self.state.connection() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM cas_objects").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM promotions").fetchone()[0], 0)
            order.append(directory)

        with (patch.object(kb.os, "fsync", side_effect=fsync),
              patch.object(kb.os, "replace", side_effect=replace),
              patch.object(kb, "sync_directory", side_effect=sync_dir)):
            self.assertEqual(self.state.store_cas(collect, json.dumps(inspected)), HASH)
        self.assertEqual(order[:3], ["file fsync", "rename", path.parent])
        self.assertFalse(stat.S_IMODE(path.stat().st_mode) & 0o222)
        self.assertNotEqual(path.read_bytes(), Path(collect["artifact_path"]).read_bytes())
        with self.state.connection() as db:
            self.assertEqual(db.execute("SELECT bytes_sha256 FROM cas_objects").fetchone()[0],
                             inspected["repacked_sha256"])

    def test_collect_inspect_and_repacked_hashes_must_bind(self):
        collect, inspected = self.replies()
        data = json.dumps(inspected)
        for reply in (None, [], {}, dict(collect, rejected_count=True), dict(collect, rejected_count=1),
                      dict(collect, status="too_large"), dict(collect, bytes=999)):
            with self.subTest(reply=reply), self.assertRaises(kb.CasError):
                self.state.store_cas(reply, data)
        with self.assertRaisesRegex(kb.CasError, "source hash disagrees"):
            self.state.store_cas(collect, json.dumps(dict(inspected, source_sha256="f" * 64)))
        Path(collect["artifact_path"]).write_bytes(b"changed collected bytes")
        with self.assertRaisesRegex(kb.CasError, "collect bytes or hash changed"):
            self.state.store_cas(collect, data)
        self.replies()
        Path(inspected["repacked_path"]).write_bytes(b"changed repack bytes")
        with self.assertRaisesRegex(kb.CasError, "repacked byte hash mismatch"):
            self.state.store_cas(collect, data)
        self.assertFalse(self.state.cas_path(HASH).exists())

    def test_inspect_rejects_malformed_and_nonpassing_responses(self):
        collect, inspected = self.replies()
        for raw in (None, [], {}, "null", "[]", '{"ok":true,"ok":false}', '{"ok":1e999}', '{"ok":NaN}',
                    json.dumps(dict(inspected, extra=1)), json.dumps(dict(inspected, ok=1)),
                    json.dumps(dict(inspected, security_alerts={})),
                    json.dumps(dict(inspected, security_alerts=[{"kind": "canary_hit", "detail": "x"}])),
                    json.dumps(dict(inspected, security_alerts=[{"kind": [], "detail": "x"}])),
                    json.dumps(dict(inspected, repacked_path="relative.tar")),
                    json.dumps(dict(inspected, repacked_sha256="sha256:" + "0" * 64)),
                    json.dumps(dict(inspected, canonical_hash=HASH.upper())),
                    json.dumps(dict(inspected, claim_status="absent")),
                    json.dumps(dict(inspected, ok=False, reasons=["rejected"], canonical_hash=None,
                                    repacked_path=None, repacked_sha256=None))):
            with self.subTest(raw=raw), self.assertRaises(kb.CasError):
                self.state.store_cas(collect, raw)
        self.assertFalse(self.state.cas_path(HASH).exists())

    def test_existing_object_is_never_rewritten(self):
        self.save()
        path = self.state.cas_path(HASH)
        original = path.read_bytes()
        with patch.object(kb.os, "replace", side_effect=AssertionError("immutable object was replaced")):
            self.assertEqual(self.save(), HASH)
            collect, inspected = self.replies()
            new_bytes = b"different valid bytes at the same canonical key"
            Path(inspected["repacked_path"]).write_bytes(new_bytes)
            with self.assertRaisesRegex(kb.CasError, "existing CAS object or repack differs"):
                self.state.store_cas(collect, json.dumps(dict(inspected, repacked_sha256=sha(new_bytes))))
        self.assertEqual(path.read_bytes(), original)

    def test_durability_failure_leaves_only_a_reported_orphan(self):
        collect, inspected = self.replies()
        with patch.object(kb, "sync_directory", side_effect=OSError("fsync failed")), self.assertRaises(kb.CasError):
            self.state.store_cas(collect, json.dumps(inspected))
        with self.state.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM cas_objects").fetchone()[0], 0)
        inspector = Mock(side_effect=AssertionError("orphan must not be promoted or inspected"))
        self.assertEqual(self.state.recover_cas(inspector), {"orphan_objects": [HASH], "affected_jobs": []})
        inspector.assert_not_called()
        self.assertEqual(self.save(), HASH)
        self.assertEqual(self.state.recover_cas(inspector)["orphan_objects"], [HASH])
        self.assertEqual(self.state.status()["jobs"][0]["promotions"], [])

    def test_promotion_requires_bound_passing_verification(self):
        self.save()
        self.accept()
        self.accept("attempt-2")
        with self.assertRaisesRegex(kb.CasError, "bound PASS"):
            self.promote()
        self.verify("wrong-attempt", attempt_id="attempt-2")
        self.verify("wrong-evaluator", evaluator_id="unregistered")
        self.verify("wrong-artifact", artifact_hash=OTHER)
        self.verify("failed-verification", status="fail")
        with self.assertRaisesRegex(kb.CasError, "bound PASS"):
            self.promote()
        self.assertEqual(self.state.status()["jobs"][0]["promotions"], [])
        self.verify()
        self.assertEqual(self.promote(), {"status": "ok", "deduplicated": False})

    def test_promotion_requires_an_accepted_and_stored_artifact(self):
        self.accept()
        self.verify()
        with self.assertRaises(kb.CasIntegrityError):
            self.promote()
        self.save()
        self.accept("no-claim", claim_status="absent")
        self.accept("failed-service", service_result="exit-code")
        for aid in ("no-claim", "failed-service"):
            self.verify(aid, attempt_id=aid)
            with self.subTest(aid=aid), self.assertRaisesRegex(kb.CasError, "accepted attempt"):
                self.promote(attempt_id=aid)
        self.assertEqual(self.state.status()["jobs"][0]["promotions"], [])

    def test_same_slot_same_hash_is_idempotent_including_concurrent_calls(self):
        self.save()
        self.accept()
        self.verify()
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: self.promote(), range(6)))
        self.assertTrue(all(result["status"] == "ok" for result in results))
        self.assertEqual(sum(not result["deduplicated"] for result in results), 1)
        self.assertEqual(len(self.state.status()["jobs"][0]["promotions"]), 1)
        with self.state.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE kind = 'artifact_promoted'")
                             .fetchone()[0], 1)

    def test_same_slot_different_verified_hash_quarantines_without_overwriting(self):
        self.record_promoted()
        self.save(OTHER)
        self.accept("attempt-2", OTHER)
        self.verify("v2", "attempt-2", OTHER)
        self.assertEqual(self.promote(attempt_id="attempt-2", artifact_hash=OTHER)["status"],
                         "quarantined(logic_error)")
        job = self.state.status()["jobs"][0]
        self.assertEqual(job["status"], "quarantined(logic_error)")
        self.assertEqual(job["promotions"], [{"slot": "final#0", "artifact_hash": HASH, "attempt_id": "attempt-1"}])
        self.assertTrue(self.state.cas_path(OTHER).is_file())

    def test_job_promoted_requires_final_slot_and_bound_pass(self):
        self.accept()
        self.state.advance_stage(JOB, "verify")
        self.state.advance_stage(JOB, "review")
        self.state.advance_stage(JOB, "promote")
        with self.state.connection() as db:
            db.execute("INSERT INTO promotions VALUES (?, 'build#0', ?, 'attempt-1')", (JOB, HASH))
        self.verify()
        with self.assertRaisesRegex(kb.StateError, "bound PASS"):
            self.state.set_job_status(JOB, "promoted")
        with self.state.connection() as db:
            db.execute("INSERT INTO promotions VALUES (?, 'final#0', ?, 'attempt-1')", (JOB, OTHER))
        with self.assertRaisesRegex(kb.StateError, "bound PASS"):
            self.state.set_job_status(JOB, "promoted")

    def test_recovery_checks_actual_bytes_and_does_not_read_archive_contents(self):
        self.record_promoted()
        path = self.state.cas_path(HASH)
        inspector = Mock(side_effect=self.reinspect)
        self.assertEqual(self.state.recover_cas(inspector), {"orphan_objects": [], "affected_jobs": []})
        inspector.assert_called_once_with(path)
        path.chmod(0o600)
        path.write_bytes(b"corrupt bytes")
        path.chmod(0o444)
        inspector.reset_mock()
        self.assertEqual(self.state.recover_cas(inspector)["affected_jobs"], [JOB])
        inspector.assert_not_called()
        self.assertEqual(self.state.status()["jobs"][0]["status"], "quarantined(integrity)")

    def test_recovery_quarantines_missing_object(self):
        self.record_promoted()
        path = self.state.cas_path(HASH)
        path.chmod(0o600)
        path.unlink()
        inspector = Mock(side_effect=AssertionError("missing object must not reach evaluator"))
        self.assertEqual(self.state.recover_cas(inspector), {"orphan_objects": [], "affected_jobs": [JOB]})
        self.assertFalse(path.exists())
        self.assertEqual(self.state.status()["jobs"][0]["status"], "quarantined(integrity)")

    def test_recovery_reinspects_canonical_hash(self):
        self.record_promoted()
        inspector = Mock(side_effect=lambda path: self.reinspect(path, canonical_hash=OTHER))
        self.assertEqual(self.state.recover_cas(inspector)["affected_jobs"], [JOB])
        inspector.assert_called_once_with(self.state.cas_path(HASH))
        self.assertEqual(self.state.status()["jobs"][0]["status"], "quarantined(integrity)")

    def test_recovery_rejects_malformed_inspect_without_claiming_integrity_loss(self):
        self.record_promoted()
        with self.assertRaises(kb.CasError):
            self.state.recover_cas(Mock(return_value='{"ok":true}'))
        self.assertEqual(self.state.status()["jobs"][0]["status"], "active")


if __name__ == "__main__":
    unittest.main(testRunner=unittest.TextTestRunner(verbosity=0, resultclass=PassResult))
