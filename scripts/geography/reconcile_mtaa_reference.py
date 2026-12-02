#!/usr/bin/env python3
"""Build review-only name candidates; never assign administrative identifiers.

Reads an audited Mtaa staging release and an externally supplied, checksum-pinned
reference hierarchy. Postal districts are not treated as census councils.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from import_mtaa_legacy import (
    DEFAULT_MANIFEST, FIELDS, ROOT, ImportErrorDetail, canonical_json,
    load_manifest, normalized, record_id,
)


def checked_bytes(path: Path, expected_sha256: str) -> bytes:
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ImportErrorDetail(f"Invalid SHA-256 pin for {path.name}")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ImportErrorDetail(f"SHA-256 mismatch: {path.name}")
    return raw


def read_staging(directory: Path, source_manifest: Path, manifest_checksum: str) -> tuple[list[dict], dict, dict]:
    raw_manifest = checked_bytes(directory / "manifest.json", manifest_checksum)
    release = json.loads(raw_manifest)
    if not isinstance(release, dict):
        raise ImportErrorDetail("Staging release manifest must be an object")
    source = load_manifest(source_manifest)
    expected = hashlib.sha256(canonical_json(source).encode("utf-8")).hexdigest()
    if (release.get("schemaVersion") != 1 or release.get("inputManifestCanonicalSha256") != expected
            or release.get("normalization") != source["normalization"]):
        raise ImportErrorDetail("Staging release does not match the pinned legacy source manifest")
    if release.get("source") != source["source"] or release.get("publication", {}).get("allowed") is not False:
        raise ImportErrorDetail("Expected an unpublished legacy staging release")
    hashes = release.get("outputSha256", {})
    names = {"staged.ndjson", "quarantine.ndjson", "audit.json"}
    if set(hashes) != names:
        raise ImportErrorDetail("Unexpected staging output inventory")
    verified = {name: checked_bytes(directory / name, hashes[name]) for name in sorted(names)}
    records = [json.loads(line) for line in verified["staged.ndjson"].decode("utf-8").splitlines() if line]
    audit = json.loads(verified["audit.json"])
    if audit.get("stagedRecords") != len(records):
        raise ImportErrorDetail("Staging record count differs from its audit")
    seen = set()
    for record in records:
        if not isinstance(record.get("id"), str) or record["id"] in seen:
            raise ImportErrorDetail("Staged source IDs must be present and unique")
        seen.add(record["id"])
        if (record.get("kind") != "legacy_postal_path" or record.get("status") != "staging_unverified"
                or record.get("administrativeCrosswalk") is not None or record.get("coordinates") is not None):
            raise ImportErrorDetail("Reconciliation accepts only unverified, unassigned legacy records")
        fields = record.get("fields", {})
        if set(fields) != set(FIELDS) or any(not isinstance(fields[key], str) for key in FIELDS):
            raise ImportErrorDetail("Unexpected legacy record fields")
        expected_id = record_id(source["source"]["namespace"], [fields[key] for key in FIELDS])
        if record["id"] != expected_id:
            raise ImportErrorDetail("Staged source ID does not match its normalized source identity")
    provenance = {
        "releaseManifestSha256": hashlib.sha256(raw_manifest).hexdigest(),
        "source": release["source"], "outputSha256": hashes,
        "normalization": source["normalization"], "licenses": source["licenses"],
        "coverage": source["coverage"],
        "quarantinedRecordsExcluded": audit.get("quarantinedRecords"),
    }
    return records, provenance, source


def read_reference(path: Path, checksum: str, exclusions_path: Path | None = None) -> tuple[dict, dict]:
    raw = checked_bytes(path, checksum)
    reference = json.loads(raw)
    if not isinstance(reference, dict):
        raise ImportErrorDetail("Reference hierarchy must be an object")
    metadata = reference.get("metadata", {})
    if (not isinstance(metadata, dict) or metadata.get("country") != "TZ"
            or not isinstance(metadata.get("version"), str) or not metadata["version"]):
        raise ImportErrorDetail("Reference must declare country TZ and a nonempty snapshot version")
    seen = set()
    for collection in ("regions", "councils", "wards"):
        rows = reference.get(collection)
        if not isinstance(rows, list):
            raise ImportErrorDetail(f"Reference {collection} must be an array")
        for row in rows:
            if not isinstance(row, dict):
                raise ImportErrorDetail(f"Reference {collection} entries must be objects")
            if any(not isinstance(row.get(key), str) or not row[key].strip() for key in ("id", "name")):
                raise ImportErrorDetail(f"Reference {collection} requires nonempty IDs and names")
            if row["id"] in seen:
                raise ImportErrorDetail(f"Duplicate reference ID: {row['id']}")
            seen.add(row["id"])
    regions = {row["id"]: row for row in reference["regions"]}
    councils = {row["id"]: row for row in reference["councils"]}
    wards = {row["id"]: row for row in reference["wards"]}
    if any(row.get("regionId") not in regions for row in councils.values()):
        raise ImportErrorDetail("Reference council has an unknown parent region")
    if any(row.get("councilId") not in councils or row.get("kind") not in ("ward", "shehia") for row in wards.values()):
        raise ImportErrorDetail("Reference ward/shehia has an invalid kind or parent council")
    exclusions = {}
    exclusion_evidence = None
    if exclusions_path is not None:
        exclusion_bytes = exclusions_path.read_bytes()
        findings = json.loads(exclusion_bytes)
        if (not isinstance(findings, dict) or findings.get("referenceSha256") != checksum
                or not isinstance(findings.get("exclusions"), list)):
            raise ImportErrorDetail("Reference exclusions do not match this reference checksum")
        for finding in findings["exclusions"]:
            if not isinstance(finding, dict):
                raise ImportErrorDetail("Reference exclusions must be objects")
            identity = finding.get("referenceId")
            if identity not in wards or identity in exclusions:
                raise ImportErrorDetail("Reference exclusion ID is unknown or repeated")
            if not finding.get("reason") or not isinstance(finding.get("evidenceUrls"), list) or not finding["evidenceUrls"]:
                raise ImportErrorDetail("Every reference exclusion requires a reason and evidence URLs")
            exclusions[identity] = finding
        exclusion_evidence = {"sha256": hashlib.sha256(exclusion_bytes).hexdigest(),
                              "findings": [exclusions[key] for key in sorted(exclusions)]}
    index = {"regions": regions, "councils": councils, "wards": wards, "excludedIds": set(exclusions)}
    provenance = {"sha256": checksum, "metadata": metadata,
                  "counts": {"regions": len(regions), "councils": len(councils), "wardsOrShehia": len(wards)},
                  "referenceExclusions": exclusion_evidence}
    return index, provenance


def read_region_aliases(path: Path | None, source: dict, reference_checksum: str,
                       reference: dict, records: list[dict]) -> tuple[dict, dict | None]:
    if path is None:
        return {}, None
    raw = path.read_bytes()
    registry = json.loads(raw)
    source_pin = hashlib.sha256(canonical_json(source).encode("utf-8")).hexdigest()
    if (not isinstance(registry, dict) or registry.get("schemaVersion") != 1
            or registry.get("kind") != "mtaa-region-name-review-aliases"
            or registry.get("sourceManifestCanonicalSha256") != source_pin
            or registry.get("referenceSha256") != reference_checksum
            or not isinstance(registry.get("aliases"), list)):
        raise ImportErrorDetail("Region alias registry does not match the pinned source/reference inputs")
    source_pairs = {(row["fields"]["regionName"], row["fields"]["regionPostalPrefix"]) for row in records}
    exact_names = {normalized(region["name"]) for region in reference["regions"].values()}
    aliases = {}
    for alias in registry["aliases"]:
        if not isinstance(alias, dict):
            raise ImportErrorDetail("Region aliases must be objects")
        pair = (alias.get("sourceRegionName"), alias.get("sourceRegionPostalPrefix"))
        if pair not in source_pairs:
            raise ImportErrorDetail("Region alias source name/prefix is absent from the staging release")
        key = tuple(normalized(value) for value in pair)
        target = reference["regions"].get(alias.get("referenceRegionId"))
        if key in aliases or key[0] in exact_names:
            raise ImportErrorDetail("Region alias duplicates or overrides an existing region match")
        if target is None or target["name"] != alias.get("referenceRegionName"):
            raise ImportErrorDetail("Region alias target differs from the pinned reference")
        evidence = alias.get("evidenceUrls")
        if (alias.get("scope") != "review_candidates_only" or not isinstance(alias.get("id"), str)
                or not alias["id"] or not isinstance(evidence, list) or not evidence
                or any(not isinstance(url, str) or not url.startswith("https://") for url in evidence)):
            raise ImportErrorDetail("Region alias requires an ID, review-only scope and evidence URLs")
        aliases[key] = alias
    return aliases, {"sha256": hashlib.sha256(raw).hexdigest(), "registry": registry}


def candidates_for_review(records: list[dict], reference: dict, namespace: str,
                          region_aliases: dict | None = None) -> tuple[list[dict], dict]:
    region_aliases = region_aliases or {}
    by_region_name = defaultdict(list)
    by_region_and_ward = defaultdict(list)
    for region in reference["regions"].values():
        by_region_name[normalized(region["name"])].append(region)
    for ward in reference["wards"].values():
        if ward["id"] in reference["excludedIds"]:
            continue
        council = reference["councils"][ward["councilId"]]
        region = reference["regions"][council["regionId"]]
        by_region_and_ward[(region["id"], normalized(ward["name"]))].append({
            "id": ward["id"], "kind": ward["kind"], "name": ward["name"],
            "councilId": council["id"], "councilName": council["name"],
            "regionId": region["id"], "regionName": region["name"],
            "evidence": "exact_normalized_ward_name_in_candidate_region",
        })
    groups = {}
    for record in records:
        raw = tuple(record["fields"][field] for field in FIELDS[:6])
        key = tuple(normalized(value) for value in raw)
        group = groups.setdefault(key, {"raw": raw, "sourceRecordIds": []})
        group["raw"] = min(group["raw"], raw)
        group["sourceRecordIds"].append(record["id"])
    output = []
    statuses = Counter()
    alias_scopes = 0
    for key, group in sorted(groups.items()):
        digest = hashlib.sha256((namespace + "\0postal-ward\0" + canonical_json(key)).encode("utf-8")).hexdigest()
        regions = sorted(by_region_name[key[0]], key=lambda row: row["id"])
        alias = region_aliases.get((key[0], key[1])) if not regions else None
        region_match = "exact_name" if regions else "unmatched"
        if alias is not None:
            regions = [reference["regions"][alias["referenceRegionId"]]]
            region_match = "explicit_review_alias"
            alias_scopes += 1
        candidates = sorted([candidate for region in regions
                             for candidate in by_region_and_ward[(region["id"], key[4])]], key=lambda row: row["id"])
        if not regions:
            status = "unmatched_region"
        elif len(regions) > 1:
            status = "ambiguous_region"
        elif not candidates:
            status = "unmatched_ward"
        elif len(candidates) > 1:
            status = "ambiguous_ward"
        else:
            status = "single_name_candidate"
        statuses[status] += 1
        output.append({
            "legacyPostalWardId": f"{namespace}:postal-ward:{digest}",
            "legacyFields": dict(zip(FIELDS[:6], group["raw"])),
            "sourceRecordIds": sorted(group["sourceRecordIds"]),
            "candidateStatus": status, "candidates": candidates,
            "regionMatch": region_match, "regionCandidateIds": [region["id"] for region in regions],
            "reviewRegionAliasId": alias["id"] if alias is not None else None,
            "reviewState": "pending_review", "selectedReferenceId": None,
            "administrativeCrosswalk": None, "activationAllowed": False,
            "councilInferenceUsed": False, "postcodeMatchUsed": False,
        })
    output.sort(key=lambda row: row["legacyPostalWardId"])
    audit = {
        "legacySourceRecords": len(records), "legacyPostalWardScopes": len(output),
        "candidateStatusCounts": dict(sorted(statuses.items())),
        "candidateReferences": sum(len(row["candidates"]) for row in output),
        "referenceWardsExcluded": len(reference["excludedIds"]),
        "explicitRegionAliasScopes": alias_scopes,
        "approvedAssignments": 0,
        "legacyRegionNamesWithoutExactReferenceName": sorted({group["raw"][0] for key, group in groups.items()
                                                              if not by_region_name[key[0]]}),
    }
    return output, audit


def write_review(output: Path, staging: Path, records: list[dict], audit: dict, provenance: dict) -> None:
    output = output.resolve()
    if output.is_relative_to(ROOT) or output.is_relative_to(staging.resolve()):
        raise ImportErrorDetail("Review output must be outside the tooling checkout and input staging directory")
    if output.exists():
        raise ImportErrorDetail("Review output already exists; use a new path")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".mtaa-review-", dir=output.parent))
    try:
        with (temporary / "review-candidates.ndjson").open("w", encoding="utf-8", newline="\n") as handle:
            for record in records:
                handle.write(canonical_json(record) + "\n")
        (temporary / "audit.json").write_text(canonical_json(audit) + "\n", encoding="utf-8")
        manifest = {
            "schemaVersion": 1, "kind": "administrative_name_review_candidates",
            "publicationAllowed": False, "activationAllowed": False,
            "matching": "Exact normalized ward names within exact-name or explicitly registered review-only region scopes; no fuzzy, postcode or council inference",
            "inputs": provenance,
            "outputSha256": {name: hashlib.sha256((temporary / name).read_bytes()).hexdigest()
                             for name in ("review-candidates.ndjson", "audit.json")},
        }
        (temporary / "manifest.json").write_text(canonical_json(manifest) + "\n", encoding="utf-8")
        output.mkdir()
        published = []
        try:
            for name in ("review-candidates.ndjson", "audit.json", "manifest.json"):
                os.link(temporary / name, output / name)
                published.append(name)
        except BaseException:
            for name in published:
                try:
                    if (output / name).samefile(temporary / name):
                        (output / name).unlink()
                except FileNotFoundError:
                    pass
            try:
                output.rmdir()
            except OSError:
                pass
            raise
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def run_reconciliation(staging: Path, reference_path: Path, reference_checksum: str, output: Path,
                       source_manifest: Path = DEFAULT_MANIFEST,
                       exclusions_path: Path | None = None, *, staging_manifest_sha256: str,
                       region_aliases_path: Path | None = None) -> dict:
    records, legacy_provenance, source = read_staging(staging, source_manifest, staging_manifest_sha256)
    reference, reference_provenance = read_reference(reference_path, reference_checksum, exclusions_path)
    aliases, alias_provenance = read_region_aliases(region_aliases_path, source, reference_checksum, reference, records)
    candidates, audit = candidates_for_review(records, reference, source["source"]["namespace"], aliases)
    write_review(output, staging, candidates, audit,
                 {"legacyStaging": legacy_provenance, "reference": reference_provenance,
                  "regionReviewAliases": alias_provenance})
    return audit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--staging-manifest-sha256", required=True,
                        help="Independent SHA-256 pin from the audited importer release receipt")
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--reference-sha256", required=True)
    parser.add_argument("--reference-exclusions", type=Path)
    parser.add_argument("--region-review-aliases", type=Path)
    parser.add_argument("--source-manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        audit = run_reconciliation(args.staging, args.reference, args.reference_sha256,
                                   args.output, args.source_manifest, args.reference_exclusions,
                                   staging_manifest_sha256=args.staging_manifest_sha256,
                                   region_aliases_path=args.region_review_aliases)
    except (ImportErrorDetail, OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Mtaa reconciliation stopped: {exc}\n")
    print(canonical_json(audit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
