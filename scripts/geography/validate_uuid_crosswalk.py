#!/usr/bin/env python3
"""Validate a proposed locations UUID crosswalk against independently pinned inputs.

Offline review tooling only. A passing report is neither evidence authentication
nor permission to activate exact geography. No network or database operations.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any


CONTRACT = "mtaa-locations-uuid-crosswalk-v1"
SNAPSHOT = "mtaa-locations-source-snapshot-v1"
REPORT = "mtaa-locations-crosswalk-report-v1"
MAX_BYTES = 32 * 1024 * 1024
MAX_ROWS = 100_000
SHA256 = re.compile(r"^[0-9a-f]{64}$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
PROJECT = re.compile(r"^[a-z]{20}$")
LOCATION_FIELDS = ("id", "name", "region", "district", "ward", "latitude", "longitude")


class CrosswalkError(ValueError):
    """A generic code suitable for a report; never includes source row values."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise CrosswalkError(code)


def fields(value: Any, required: set[str], optional: set[str] | None = None) -> dict:
    require(isinstance(value, dict), "invalid_object")
    require(required <= value.keys() <= required | (optional or set()), "invalid_fields")
    return value


def text(value: Any, limit: int = 160) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip() and len(value) <= limit


def timestamp(value: Any) -> datetime:
    require(isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value)), "invalid_timestamp")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise CrosswalkError("invalid_timestamp") from exc


def duplicate_safe_object(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        require(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def reject_constant(_: str) -> None:
    raise CrosswalkError("nonfinite_json_number")


def load_pinned(path: Path, expected_sha256: str) -> Any:
    require(bool(SHA256.fullmatch(expected_sha256)), "invalid_sha256_pin")
    with path.open("rb") as handle:
        data = handle.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES, "input_too_large")
    require(hashlib.sha256(data).hexdigest() == expected_sha256, "input_hash_mismatch")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=duplicate_safe_object,
                          parse_constant=reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise CrosswalkError("invalid_json") from exc


def location_fingerprint(row: dict) -> str:
    """Digest all v1 location fields. The caller must supply a current DB read.

    Strings are not case-folded, trimmed or guessed. Numbers use decimal JSON
    spelling produced by this function; use the same function on both exports.
    This fingerprint is not a coordinate or address-verification assertion.
    """
    fields(row, set(LOCATION_FIELDS))
    require(isinstance(row["id"], str) and bool(UUID.fullmatch(row["id"])), "invalid_source_uuid")
    for key in ("name", "region", "district", "ward"):
        require(row[key] is None or isinstance(row[key], str), "invalid_location_field")
        require(row[key] is None or len(row[key]) <= 2048, "invalid_location_field")
    for key, bound in (("latitude", 90), ("longitude", 180)):
        number = row[key]
        require(number is None or (type(number) in (int, float) and math.isfinite(number) and abs(number) <= bound), "invalid_location_coordinate")
    canonical = json.dumps([row[key] for key in LOCATION_FIELDS], ensure_ascii=False,
                           separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def catalog_index(catalog: Any) -> tuple[str, dict[str, list[str]]]:
    require(isinstance(catalog, dict), "invalid_catalog")
    metadata = catalog.get("metadata")
    require(isinstance(metadata, dict) and metadata.get("country") == "TZ" and text(metadata.get("version")), "invalid_catalog")
    paths: dict[str, list[str]] = {}
    kinds: dict[str, str] = {}
    rows = [catalog.get(key) for key in ("regions", "councils", "wards")]
    require(all(isinstance(group, list) for group in rows), "invalid_catalog")
    require(0 < sum(len(group) for group in rows) <= MAX_ROWS, "invalid_catalog_size")
    for kind, group in zip(("region", "council", "ward"), rows):
        for row in group:
            require(isinstance(row, dict) and text(row.get("id")) and text(row.get("name"), 512), "invalid_catalog_place")
            place_id = row["id"]
            require(place_id not in paths, "duplicate_catalog_id")
            if kind == "region":
                path = [place_id]
            else:
                parent = row.get("regionId" if kind == "council" else "councilId")
                require(isinstance(parent, str) and kinds.get(parent) == ("region" if kind == "council" else "council"), "invalid_catalog_parent")
                if kind == "ward":
                    require(row.get("kind") in ("ward", "shehia"), "invalid_catalog_kind")
                path = [*paths[parent], place_id]
            paths[place_id] = path
            kinds[place_id] = kind
    return metadata["version"], paths


def validate_crosswalk(crosswalk: Any, source: Any, catalog: Any, *,
                       source_sha256: str, catalog_sha256: str, crosswalk_sha256: str,
                       project_ref: str, as_of: datetime) -> dict:
    """Assess a proposal. All inputs must come from trusted, independently pinned reads.

    It deliberately returns no executable mappings, coordinates, reviewer IDs or
    evidence references. Consumers must never treat this report as authorization.
    """
    require(isinstance(project_ref, str) and bool(PROJECT.fullmatch(project_ref)), "invalid_project_binding")
    require(isinstance(as_of, datetime) and as_of.tzinfo is not None and as_of.utcoffset() is not None, "invalid_as_of")
    require(all(isinstance(value, str) and bool(SHA256.fullmatch(value)) for value in
                (source_sha256, catalog_sha256, crosswalk_sha256)), "invalid_sha256_pin")
    fields(source, {"contract", "source", "capturedAt", "rows"})
    require(source["contract"] == SNAPSHOT, "unsupported_snapshot_contract")
    binding = {"system": "makazi", "projectRef": project_ref, "relation": "public.locations"}
    require(source["source"] == binding, "source_binding_mismatch")
    require(timestamp(source["capturedAt"]) <= as_of, "future_source_snapshot")
    require(isinstance(source["rows"], list) and len(source["rows"]) <= MAX_ROWS, "invalid_source_rows")
    source_rows: dict[str, str] = {}
    for row in source["rows"]:
        fields(row, {"id", "revisionSha256"})
        require(isinstance(row["id"], str) and bool(UUID.fullmatch(row["id"])), "invalid_source_uuid")
        require(isinstance(row["revisionSha256"], str) and bool(SHA256.fullmatch(row["revisionSha256"])), "invalid_source_revision")
        require(row["id"] not in source_rows, "duplicate_source_uuid")
        source_rows[row["id"]] = row["revisionSha256"]

    version, paths = catalog_index(catalog)
    fields(crosswalk, {"contract", "source", "catalog", "entries"})
    require(crosswalk["contract"] == CONTRACT, "unsupported_crosswalk_contract")
    require(crosswalk["source"] == {**binding, "snapshotSha256": source_sha256}, "crosswalk_source_mismatch")
    require(crosswalk["catalog"] == {"version": version, "sha256": catalog_sha256}, "crosswalk_catalog_mismatch")
    require(isinstance(crosswalk["entries"], list) and len(crosswalk["entries"]) <= MAX_ROWS, "invalid_crosswalk_entries")

    seen: set[str] = set()
    counts: Counter[str] = Counter()
    relationships: Counter[str] = Counter()
    for entry in crosswalk["entries"]:
        fields(entry, {"sourceId", "sourceRevisionSha256", "catalogPlaceId", "catalogPath", "relationship", "review"})
        source_id = entry["sourceId"]
        require(isinstance(source_id, str) and source_id in source_rows, "unknown_source_uuid")
        require(source_id not in seen, "ambiguous_source_uuid")
        seen.add(source_id)
        require(entry["sourceRevisionSha256"] == source_rows[source_id], "stale_source_revision")
        review = fields(entry["review"], {"status", "evidenceRef", "reviewerId", "reviewedAt"})
        status = review["status"]
        require(isinstance(status, str) and status in ("pending", "verified", "rejected"), "invalid_review_status")
        target = entry["catalogPlaceId"]
        if target is None:
            require(status != "verified" and entry["catalogPath"] == [] and entry["relationship"] is None, "missing_reviewed_target")
        else:
            require(isinstance(target, str) and target in paths, "unknown_catalog_place")
            require(entry["catalogPath"] == paths[target], "catalog_path_mismatch")
            require(entry["relationship"] in ("same_place", "within"), "invalid_relationship")
        if status in ("verified", "rejected"):
            require(text(review["evidenceRef"], 512), "missing_review_evidence")
            require(isinstance(review["reviewerId"], str) and bool(UUID.fullmatch(review["reviewerId"])), "invalid_reviewer")
            require(timestamp(review["reviewedAt"]) <= as_of, "future_review")
        else:
            require(all(review[key] is None for key in ("evidenceRef", "reviewerId", "reviewedAt")), "pending_review_metadata")
        counts[status] += 1
        if status == "verified":
            relationships[entry["relationship"]] += 1

    return {
        "contract": REPORT,
        "status": "structurally_valid_for_review",
        "scope": "supplied_snapshot_only",
        "activationAllowed": False,
        "reviewEvidenceAuthenticated": False,
        "source": binding,
        "sourceCapturedAt": source["capturedAt"],
        "sourceSnapshotSha256": source_sha256,
        "catalogVersion": version,
        "catalogSha256": catalog_sha256,
        "crosswalkSha256": crosswalk_sha256,
        "sourceRows": len(source_rows),
        "crosswalkEntries": len(seen),
        "sourceRowsWithoutEntry": len(source_rows) - len(seen),
        "declaredReviewStatusCounts": {key: counts[key] for key in ("pending", "verified", "rejected")},
        "declaredVerifiedRelationships": {key: relationships[key] for key in ("same_place", "within")},
        "checkedAt": as_of.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "catalog", "crosswalk"):
        parser.add_argument(f"--{name}", type=Path, required=True)
        parser.add_argument(f"--{name}-sha256", required=True)
    parser.add_argument("--project-ref", required=True)
    parser.add_argument("--as-of", required=True, help="UTC timestamp used for a reproducible review")
    parser.add_argument("--report", type=Path, required=True, help="New output file; existing files are never overwritten")
    args = parser.parse_args(argv)
    try:
        source = load_pinned(args.source, args.source_sha256)
        catalog = load_pinned(args.catalog, args.catalog_sha256)
        crosswalk = load_pinned(args.crosswalk, args.crosswalk_sha256)
        report = validate_crosswalk(crosswalk, source, catalog,
            source_sha256=args.source_sha256, catalog_sha256=args.catalog_sha256,
            crosswalk_sha256=args.crosswalk_sha256, project_ref=args.project_ref,
            as_of=timestamp(args.as_of))
        with args.report.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except CrosswalkError as exc:
        print(json.dumps({"status": "invalid", "code": str(exc), "activationAllowed": False}), file=sys.stderr)
        return 1
    except OSError:
        print(json.dumps({"status": "invalid", "code": "file_unavailable_or_report_exists", "activationAllowed": False}), file=sys.stderr)
        return 1
    print(json.dumps({"status": report["status"], "crosswalkEntries": report["crosswalkEntries"], "activationAllowed": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
