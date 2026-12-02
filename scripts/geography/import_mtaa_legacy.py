#!/usr/bin/env python3
"""Audit a pinned Mtaa CSV checkout into offline, unverified staging files.

Python standard library only. This does not publish a location catalogue, modify a
database, infer administrative councils, geocode, or correct source postcodes.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata
from collections import Counter, defaultdict


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "data/tanzania/mtaa-legacy-source-manifest.json"
FIELDS = (
    "regionName", "regionPostalPrefix", "postalDistrictName", "districtPostalPrefix",
    "wardName", "wardPostcode", "streetOrVillageName", "placeOrHamletName",
)
HEADERS = {
    ("region", "regioncode", "district", "districtcode", "ward", "wardcode", "street", "places"),
    ("region", "postcode", "district", "postcode", "ward", "postcode", "street", "places"),
}
NORMALIZATION = "unicode-nfkc-casefold-collapse-whitespace-v1"


class ImportErrorDetail(ValueError):
    """An input cannot be safely audited under the pinned source contract."""


def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def record_digest(row: list[str]) -> str:
    return hashlib.sha256(canonical_json([normalized(v) for v in row]).encode("utf-8")).hexdigest()


def record_id(namespace: str, row: list[str]) -> str:
    # Identity excludes file order, line numbers and snapshot version. Parent names
    # and every postcode remain part of the key: same-named places do not merge.
    digest = hashlib.sha256((namespace + "\0" + canonical_json(
        [normalized(v) for v in row])).encode("utf-8")).hexdigest()
    return f"{namespace}:record:{digest}"


def parse_csv(raw: bytes, relative_path: str) -> list[dict]:
    records = []
    try:
        # Parse exactly the bytes whose checksum was accepted. Reopening a path
        # here would allow a later file mutation to bypass source verification.
        with io.StringIO(raw.decode("utf-8-sig"), newline="") as handle:
            reader = csv.reader(handle, strict=True)
            header = next(reader, None)
            if header is None or tuple(normalized(v) for v in header) not in HEADERS:
                raise ImportErrorDetail(f"Unrecognized CSV header: {relative_path}")
            previous_line = reader.line_num
            for index, row in enumerate(reader, start=1):
                records.append({
                    "fields": row,
                    "reference": {"path": relative_path, "recordNumber": index,
                                  "lineStart": previous_line + 1, "lineEnd": reader.line_num,
                                  "rawFields": row},
                })
                previous_line = reader.line_num
    except (csv.Error, UnicodeError) as exc:
        raise ImportErrorDetail(f"Invalid CSV/UTF-8 in {relative_path}: {exc}") from exc
    return records


def load_manifest(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    if manifest.get("schemaVersion") != 1 or manifest.get("normalization") != NORMALIZATION:
        raise ImportErrorDetail("Unsupported source manifest or normalization version")
    source = manifest.get("source", {})
    if not re.fullmatch(r"[0-9a-f]{40}", source.get("commit", "")):
        raise ImportErrorDetail("Manifest must pin a full Git commit")
    if not re.fullmatch(r"[a-z0-9][a-z0-9:-]{1,80}", source.get("namespace", "")):
        raise ImportErrorDetail("Manifest has an invalid source namespace")
    files = manifest.get("files", [])
    if not files or len({item.get("path") for item in files}) != len(files):
        raise ImportErrorDetail("Manifest must enumerate unique source files")
    for item in files:
        if not re.fullmatch(r"locations/[a-z0-9-]+\.csv", item.get("path", "")):
            raise ImportErrorDetail("Source paths must be locations/*.csv")
        if not re.fullmatch(r"[0-9a-f]{64}", item.get("sha256", "")):
            raise ImportErrorDetail("Every source CSV requires a SHA-256 checksum")
        if type(item.get("rows")) is not int or item["rows"] < 0:
            raise ImportErrorDetail("Every source CSV requires an expected row count")
    return manifest


def read_inputs(source_root: Path, manifest: dict, *, verify_git: bool = True) -> tuple[list[dict], list[dict]]:
    source_root = source_root.resolve()
    if verify_git:
        try:
            head = subprocess.run(["git", "-C", str(source_root), "rev-parse", "HEAD"],
                                  check=True, capture_output=True, text=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ImportErrorDetail("Input must be a Git checkout at the pinned commit") from exc
        if head != manifest["source"]["commit"]:
            raise ImportErrorDetail(f"Source HEAD {head} differs from the pinned manifest commit")
    expected = {item["path"] for item in manifest["files"]}
    actual = {str(path.relative_to(source_root)).replace(os.sep, "/")
              for path in (source_root / "locations").glob("*.csv")}
    if expected != actual:
        raise ImportErrorDetail(f"CSV inventory differs: missing={sorted(expected-actual)}, extra={sorted(actual-expected)}")
    # Check every byte before parsing or creating output. No network fetch occurs.
    verified = []
    verified_bytes = {}
    for item in sorted(manifest["files"], key=lambda value: value["path"]):
        path = source_root / item["path"]
        if path.is_symlink() or not path.resolve().is_relative_to(source_root):
            raise ImportErrorDetail(f"Source file escapes checkout: {item['path']}")
        raw = path.read_bytes()
        checksum = hashlib.sha256(raw).hexdigest()
        if checksum != item["sha256"]:
            raise ImportErrorDetail(f"SHA-256 mismatch: {item['path']}")
        verified.append({"path": item["path"], "sha256": checksum,
                         "bytes": len(raw), "rows": item["rows"]})
        verified_bytes[item["path"]] = raw
    records = []
    for item in verified:
        parsed = parse_csv(verified_bytes[item["path"]], item["path"])
        if len(parsed) != item["rows"]:
            raise ImportErrorDetail(f"Row count mismatch: {item['path']}")
        records.extend(parsed)
    return records, verified


def row_reasons(row: list[str], manifest: dict) -> set[str]:
    if len(row) != len(FIELDS):
        return {"invalid_column_count"}
    reasons = set()
    values = [value.strip() for value in row]
    if any(not value for value in values[:6]):
        reasons.add("missing_hierarchy_field")
    if not values[6] and not values[7]:
        reasons.add("missing_locality")
    if not re.fullmatch(r"[0-9]{2}", values[1]):
        reasons.add("invalid_region_postal_prefix")
    if not re.fullmatch(r"[0-9]{2,3}", values[3]):
        reasons.add("invalid_district_postal_prefix")
    if not re.fullmatch(r"[0-9]{5}", values[5]):
        reasons.add("invalid_ward_postcode")
    elif not values[5].startswith(values[3]):
        reasons.add("ward_district_prefix_mismatch")
    exception = any(normalized(values[0]) == normalized(rule["regionName"])
                    and values[1] == rule["regionPostalPrefix"]
                    and values[3] in rule["districtPostalPrefixes"]
                    for rule in manifest.get("postalPrefixExceptions", []))
    if not exception and (len(values[3]) != 3 or not values[3].startswith(values[1])):
        reasons.add("district_region_prefix_mismatch")
    return reasons


def audit_records(records: list[dict], manifest: dict) -> tuple[list[dict], list[dict], dict]:
    namespace = manifest["source"]["namespace"]
    groups = {}
    trimmed_keys = set()
    raw_keys = set()
    known = defaultdict(list)
    for issue in manifest.get("knownQuarantine", []):
        known[(issue["path"], issue["recordSha256"])].append(issue)
    known_seen = set()
    # Ambiguous name/code relations are scoped by their complete parent names.
    relations = {level: {"nameToCodes": defaultdict(set), "codeToNames": defaultdict(set)}
                 for level in ("region", "postal_district", "ward")}
    for entry in records:
        row, reference = entry["fields"], entry["reference"]
        identity = record_id(namespace, row)
        raw_keys.add(tuple(row))
        trimmed_keys.add(tuple(value.strip().casefold() for value in row))
        group = groups.setdefault(identity, {"id": identity, "row": row, "references": [],
                                             "reasons": set(), "aliases": defaultdict(set)})
        # A normalized duplicate can have several raw spellings. Choose a
        # deterministic representative without discarding any raw reference.
        if tuple(row) < tuple(group["row"]):
            group["row"] = row
        group["references"].append(reference)
        group["reasons"].update(row_reasons(row, manifest))
        for field, value in zip(FIELDS, row):
            group["aliases"][field].add(value)
        issue_key = (reference["path"], record_digest(row))
        if issue_key in known:
            known_seen.add(issue_key)
            group["reasons"].update(issue["reason"] for issue in known[issue_key])
        if len(row) != 8:
            continue
        n = [normalized(value) for value in row]
        for level, parent, name, code in (
            ("region", (), n[0], n[1]),
            ("postal_district", (n[0],), n[2], n[3]),
            ("ward", (n[0], n[2]), n[4], n[5]),
        ):
            relations[level]["nameToCodes"][parent + (name,)].add(code)
            relations[level]["codeToNames"][parent + (code,)].add(name)
    if known_seen != set(known):
        raise ImportErrorDetail("Pinned quarantine evidence does not match the source records")
    accepted, quarantined = [], []
    reason_rows, reason_records = Counter(), Counter()
    for identity, group in sorted(groups.items()):
        row = group["row"]
        if len(row) == 8:
            n = [normalized(value) for value in row]
            for level, parent, name, code in (
                ("region", (), n[0], n[1]),
                ("postal_district", (n[0],), n[2], n[3]),
                ("ward", (n[0], n[2]), n[4], n[5]),
            ):
                if len(relations[level]["nameToCodes"][parent + (name,)]) > 1:
                    group["reasons"].add(f"{level}_name_has_multiple_codes")
                if len(relations[level]["codeToNames"][parent + (code,)]) > 1:
                    group["reasons"].add(f"{level}_code_has_multiple_names")
        refs = sorted(group["references"], key=lambda ref: (ref["path"], ref["recordNumber"]))
        payload = {
            "id": identity, "kind": "legacy_postal_path", "status": "staging_unverified",
            "fields": dict(zip(FIELDS, row)) if len(row) == 8 else None,
            "aliases": {key: sorted(values) for key, values in sorted(group["aliases"].items())
                        if len(values) > 1},
            "sourceReferences": refs, "administrativeCrosswalk": None, "coordinates": None,
        }
        if group["reasons"]:
            payload["status"] = "quarantined"
            payload["reasons"] = sorted(group["reasons"])
            quarantined.append(payload)
            reason_records.update(group["reasons"])
            for reason in group["reasons"]:
                reason_rows[reason] += len(refs)
        else:
            accepted.append(payload)
    conflicts = {
        level: {direction: sum(len(values) > 1 for values in table.values())
                for direction, table in maps.items()}
        for level, maps in relations.items()
    }
    audit = {
        "inputRows": len(records), "uniqueRecords": len(groups),
        "duplicateRows": {"raw": len(records)-len(raw_keys),
                          "trimAndCasefold": len(records)-len(trimmed_keys),
                          "normalized": len(records)-len(groups)},
        "stagedRecords": len(accepted), "quarantinedRecords": len(quarantined),
        "stagedSourceRows": sum(len(item["sourceReferences"]) for item in accepted),
        "quarantinedSourceRows": sum(len(item["sourceReferences"]) for item in quarantined),
        "quarantineReasons": {reason: {"records": reason_records[reason], "sourceRows": count}
                              for reason, count in sorted(reason_rows.items())},
        "conflictingRelations": conflicts,
        "blankFields": {field: sum(len(entry["fields"]) == 8 and not entry["fields"][i].strip()
                                   for entry in records) for i, field in enumerate(FIELDS)},
    }
    assert audit["stagedSourceRows"] + audit["quarantinedSourceRows"] == audit["inputRows"]
    return accepted, quarantined, audit


def write_outputs(output: Path, source_root: Path, manifest: dict, verified: list[dict],
                  accepted: list[dict], quarantined: list[dict], audit: dict) -> None:
    output = output.resolve()
    if output.is_relative_to(ROOT) or output.is_relative_to(source_root.resolve()):
        raise ImportErrorDetail("Output must be outside the application and source checkouts")
    if output.exists():
        raise ImportErrorDetail("Output directory already exists; use a new path")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".mtaa-staging-", dir=output.parent))
    try:
        for filename, records in (("staged.ndjson", accepted), ("quarantine.ndjson", quarantined)):
            with (temporary / filename).open("w", encoding="utf-8", newline="\n") as handle:
                for record in records:
                    handle.write(canonical_json(record) + "\n")
        (temporary / "audit.json").write_text(canonical_json(audit) + "\n", encoding="utf-8")
        outputs = {name: hashlib.sha256((temporary / name).read_bytes()).hexdigest()
                   for name in ("staged.ndjson", "quarantine.ndjson", "audit.json")}
        provenance = {
            "schemaVersion": 1, "source": manifest["source"], "normalization": NORMALIZATION,
            "inputManifestCanonicalSha256": hashlib.sha256(canonical_json(manifest).encode("utf-8")).hexdigest(),
            "inputs": verified, "outputSha256": outputs,
            "recordSemantics": manifest["recordSemantics"], "coverage": manifest["coverage"],
            "licenses": manifest["licenses"],
            "publication": {"allowed": False, "status": "staging_only",
                            "reason": "Unverified legacy postal references; authoritative reuse and administrative crosswalk remain unresolved"},
        }
        (temporary / "manifest.json").write_text(canonical_json(provenance) + "\n", encoding="utf-8")
        # mkdir is exclusive even when another actor creates output after the
        # earlier existence check. Link completed files without replacing any
        # existing name; manifest.json is the final completion marker.
        output.mkdir()
        published = []
        try:
            for name in ("staged.ndjson", "quarantine.ndjson", "audit.json", "manifest.json"):
                os.link(temporary / name, output / name)
                published.append(name)
        except BaseException:
            for name in published:
                candidate = output / name
                try:
                    if candidate.samefile(temporary / name):
                        candidate.unlink()
                except FileNotFoundError:
                    pass
            try:
                output.rmdir()
            except OSError:
                pass  # Preserve anything created by another actor.
            raise
        shutil.rmtree(temporary)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def run_import(source_root: Path, output: Path, manifest_path: Path = DEFAULT_MANIFEST,
               *, verify_git: bool = True) -> dict:
    manifest = load_manifest(manifest_path)
    records, verified = read_inputs(source_root, manifest, verify_git=verify_git)
    accepted, quarantined, audit = audit_records(records, manifest)
    write_outputs(output, source_root, manifest, verified, accepted, quarantined, audit)
    return audit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="Mtaa Git checkout pinned by the manifest")
    parser.add_argument("--output", required=True, type=Path, help="New directory outside both checkouts")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    args = parser.parse_args()
    try:
        audit = run_import(args.source, args.output, args.manifest)
    except (ImportErrorDetail, OSError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Mtaa import stopped: {exc}\n")
    print(canonical_json(audit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
