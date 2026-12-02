#!/usr/bin/env python3
"""Reproduce the reviewed Mtaa postal name-reference release from pinned staging.

The output is a legacy postal-name directory, not an administrative crosswalk,
current official postcode list, address verification or coordinate dataset.
This tool has no network or database access and never replaces an existing file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

SOURCE_COMMIT = "dbaa4b932be2573fc14817e2f9086cb5e9ee3a08"
MANIFEST_SHA256 = "f40b0d3f59b6047df6b60a01d5c1da6f023b3136563ad6e480ac1e500c2990ab"
STAGED_SHA256 = "859b24e5e62c11750208434c398424c13edb263a4e16bd8047e1df35e40df294"
OUTPUT_SHA256 = "8073992a8f623ba6147085b407f30f8ed674aff9e0d68ee5d64a25f7613618d7"
MAX_STAGING_BYTES = 80_000_000


def verified_bytes(path: Path, expected: str, maximum: int) -> bytes:
    if path.stat().st_size > maximum:
        raise ValueError(f"Oversized input: {path.name}")
    raw = path.read_bytes()
    if len(raw) > maximum or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Input checksum mismatch: {path.name}")
    return raw


def build(staging: Path) -> bytes:
    manifest = json.loads(verified_bytes(staging / "manifest.json", MANIFEST_SHA256, 65_536))
    if manifest["source"]["commit"] != SOURCE_COMMIT or manifest["outputSha256"]["staged.ndjson"] != STAGED_SHA256:
        raise ValueError("Unexpected staging provenance")
    rows = verified_bytes(staging / "staged.ndjson", STAGED_SHA256, MAX_STAGING_BYTES)
    groups: dict[tuple[str, ...], dict] = {}
    # Staging order is itself checksum-pinned. The first staged representative
    # preserves a real source row. Raw lower-case field tuples are the v1 ID
    # contract: do not silently change whitespace or normalization in this file.
    for line in rows.decode("utf-8").splitlines():
        row = json.loads(line)
        if row["status"] != "staging_unverified" or row["coordinates"] is not None or row["administrativeCrosswalk"] is not None:
            raise ValueError("Unexpected staged record semantics")
        fields = row["fields"]
        key = tuple(fields[field].lower() for field in ("regionName", "postalDistrictName", "wardName", "wardPostcode"))
        if key in groups:
            continue
        reference = row["sourceReferences"][0]
        identity = hashlib.sha256(json.dumps(key, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        groups[key] = {
            "id": "mtaa-postal:" + identity,
            "code": fields["wardPostcode"],
            "regionName": fields["regionName"].title(),
            "postalDistrictName": fields["postalDistrictName"].title(),
            "wardName": fields["wardName"].title(),
            "sourcePath": reference["path"],
            "sourceLine": reference["lineStart"],
        }
    records = sorted(groups.values(), key=lambda record: record["code"])
    if len(records) != 3875 or len({row["regionName"] for row in records}) != 26:
        raise ValueError("Unexpected postal reference coverage")
    release = {
        "schemaVersion": 1,
        "version": "mtaa-postal-v1-dbaa4b932be2",
        "source": {"repository": "https://github.com/bmmateru/mtaa", "commit": SOURCE_COMMIT,
                   "stagingSha256": STAGED_SHA256, "manifestSha256": MANIFEST_SHA256},
        "coverage": {"country": "TZ", "regionCount": 26, "zanzibar": False,
                     "hasCoordinates": False, "hasAdministrativeCrosswalk": False,
                     "currentOfficialDirectory": False, "quarantinedRecordsOmitted": 527},
        "records": records,
    }
    output = (json.dumps(release, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    if hashlib.sha256(output).hexdigest() != OUTPUT_SHA256:
        raise ValueError("Output differs from the reviewed v1 reference")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Output already exists; choose a new path")
    raw = build(args.staging)
    # Exclusive creation also protects against a concurrent writer.
    with args.output.open("xb") as destination:
        destination.write(raw)
    print(json.dumps({"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "records": 3875}))


if __name__ == "__main__":
    main()
