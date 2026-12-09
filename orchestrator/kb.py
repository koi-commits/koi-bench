"""Offline O01 manifest validation and idempotent submission."""

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile


MANIFEST_FIELDS = (
    "schema_version", "job_id", "request_key", "mode", "input_ref", "policy_ref",
    "recipe_id", "roles", "evaluator_id", "limits", "deadline_at",
)
ROLE_FIELDS = ("builder", "reviewer")
LIMIT_MINIMA = {
    "timeout_seconds": 1,
    "max_attempts_per_stage": 1,
    "max_review_rounds": 0,
    "max_artifact_bytes": 1,
}
ADAPTERS = ("claude", "codex")
RECIPES = ("build-review-verify-v1", "single-v1")
HASH_REF = re.compile(r"sha256:[0-9a-f]{64}")
DEADLINE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


class ManifestError(ValueError):
    """A rejected manifest or submission."""


def strict_loads(raw):
    """Decode UTF-8 JSON without duplicate keys or noninteger numbers."""
    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ManifestError(f"M01: duplicate key {key!r}")
            result[key] = value
        return result

    def reject_number(token):
        raise ManifestError(f"M02: disallowed number {token!r}")

    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        if not isinstance(raw, str):
            raise ManifestError("M01: JSON input must be UTF-8 bytes or text")
        return json.loads(raw, object_pairs_hook=object_pairs,
                          parse_float=reject_number, parse_constant=reject_number)
    except ManifestError:
        raise
    except (ValueError, TypeError, RecursionError) as exc:
        raise ManifestError(f"M01: invalid JSON ({exc})") from exc


def canonical_json(value):
    """Encode the §4.7 JSON representation."""
    def check(item):
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise ManifestError("M01: JSON object keys must be strings")
                check(child)
        elif isinstance(item, list):
            for child in item:
                check(child)
        elif item is not None and not isinstance(item, (str, int)):
            raise ManifestError("M02: only integer JSON numbers are allowed")

    try:
        check(value)
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    except ManifestError:
        raise
    except (ValueError, RecursionError) as exc:
        raise ManifestError(f"M01: cannot encode JSON ({exc})") from exc


def sha256_ref(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def policy_hash(policy):
    """Return the §4.7 hash of an authorization document without approval."""
    return sha256_ref(canonical_json({key: val for key, val in policy.items() if key != "approval"}))


def field_errors(value, fields, rule, label):
    if not isinstance(value, dict):
        return [f"{rule}: {label} must be an object"]
    return (
        [f"{rule}: unknown {label} field {key!r}" for key in value if key not in fields]
        + [f"{rule}: missing {label} field {key!r}" for key in fields if key not in value]
    )


def valid_deadline(value):
    if value is None:
        return True
    if not isinstance(value, str) or not DEADLINE.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def validate_manifest(obj):
    """Return rule-coded §4.1 errors for any decoded JSON value."""
    errors = field_errors(obj, MANIFEST_FIELDS, "M03", "manifest")
    if errors:
        return errors
    if obj["schema_version"] != "0.1":
        errors.append("M04: schema_version must be '0.1'")
    for key in ("job_id", "request_key", "evaluator_id"):
        if not isinstance(obj[key], str) or not obj[key].strip():
            errors.append(f"M04: {key} must be a nonempty string")
    if obj["mode"] not in ("engineering", "evaluation"):
        errors.append("M04: invalid mode")
    for key in ("input_ref", "policy_ref"):
        if not isinstance(obj[key], str) or not HASH_REF.fullmatch(obj[key]):
            errors.append(f"M05: {key} must be a lowercase SHA-256 reference")
    recipe = obj["recipe_id"]
    if recipe not in RECIPES:
        errors.append("M06: invalid recipe_id")
    roles = obj["roles"]
    role_errors = field_errors(roles, ROLE_FIELDS, "M07", "roles")
    errors.extend(role_errors)
    if not role_errors:
        builder, reviewer = roles["builder"], roles["reviewer"]
        if builder not in ADAPTERS:
            errors.append("M07: invalid builder")
        if recipe == "single-v1" and reviewer is not None:
            errors.append("M07: single-v1 requires a null reviewer")
        if recipe == "build-review-verify-v1" and (reviewer not in ADAPTERS or reviewer == builder):
            errors.append("M07: reviewer must be a different adapter from builder")
    limits = obj["limits"]
    limit_errors = field_errors(limits, LIMIT_MINIMA, "M08", "limits")
    errors.extend(limit_errors)
    if not limit_errors:
        for key, minimum in LIMIT_MINIMA.items():
            if type(limits[key]) is not int or limits[key] < minimum:
                errors.append(f"M08: {key} must be an integer >= {minimum}")
    if not valid_deadline(obj["deadline_at"]):
        errors.append("M09: deadline_at must be null or a valid RFC 3339 timestamp")
    if not errors:
        try:
            canonical_json(obj)
        except ManifestError as exc:
            errors.append(str(exc))
    return errors


def submit_manifest(root, raw):
    """Store a request once and return the §6.1 submission result."""
    obj = strict_loads(raw)
    errors = validate_manifest(obj)
    if errors:
        raise ManifestError("\n".join(errors))
    data = canonical_json(obj)
    jobs = Path(root) / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    key_hash = hashlib.sha256(obj["request_key"].encode("utf-8")).hexdigest()
    destination = jobs / (key_hash + ".json")

    stream = NamedTemporaryFile(dir=jobs, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(tmp, destination)
            deduplicated = False
        except FileExistsError:
            if destination.read_bytes() != data:
                raise ManifestError("M10: request_key already has a different manifest") from None
            deduplicated = True
    finally:
        tmp.unlink()
    return {"job_id": obj["job_id"], "deduplicated": deduplicated}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("submit").add_argument("manifest", type=Path)
    args = parser.parse_args(argv)
    try:
        result = submit_manifest(args.root, args.manifest.read_bytes())
    except ManifestError as exc:
        print(exc, file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"M11: submission I/O error ({exc})", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
