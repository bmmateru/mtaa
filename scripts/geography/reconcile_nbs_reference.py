#!/usr/bin/env python3
"""Compare pinned NBS source features with an immutable, corrected reference view.

All matches are review candidates. Existing identifiers are preserved; this tool
does not assign UUIDs, change parents, transform coordinates or activate data.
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
import unicodedata

from import_nbs_wards import CODE_FIELDS, LEVELS, ROOT, canonical, digest

DEFAULT_PINS = ROOT / "data/tanzania/nbs-reference-review-inputs.json"
DEFAULT_ALIASES = ROOT / "data/tanzania/nbs-reference-review-aliases.json"
SHA256 = re.compile(r"[0-9a-f]{64}")
MAX_JSON = 8 * 1024 * 1024
MAX_NDJSON = 100 * 1024 * 1024
NORMALIZATION = "Unicode NFC, whitespace collapse, casefold; punctuation and accents retained"
COUNCIL_CODES = ("reg", "dist", "counc")


class ReconciliationError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ReconciliationError(message)


def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold()


def unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON object key")
        result[key] = value
    return result


def parse_json(raw: bytes | str) -> object:
    def invalid_constant(value: str) -> None:
        raise ReconciliationError("Nonfinite JSON value: " + value)
    return json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid_constant)


def read_bytes(path: Path, limit: int, checksum: str | None = None) -> bytes:
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    require(len(raw) <= limit, "Input exceeds byte limit: " + path.name)
    if checksum is not None:
        require(isinstance(checksum, str) and bool(SHA256.fullmatch(checksum)), "Invalid independent checksum pin")
        require(digest(raw) == checksum, "SHA-256 mismatch: " + path.name)
    return raw


def load_pins(path: Path) -> tuple[dict, str]:
    raw = read_bytes(path, MAX_JSON)
    pins = parse_json(raw)
    require(isinstance(pins, dict) and pins.get("schemaVersion") == 1
            and pins.get("contract") == "mtaa-nbs-reference-inputs-v1", "Unsupported reconciliation input contract")
    for section, field in (("nbs", "manifestSha256"), ("nbs", "archiveSha256"),
                           ("reference", "sha256"), ("retirements", "sha256"), ("aliases", "sha256")):
        value = pins.get(section, {}).get(field)
        require(isinstance(value, str) and bool(SHA256.fullmatch(value)), "Missing independent input checksum pin")
    require(pins["nbs"].get("namespace") == "nbs-2022-ward-shapefiles"
            and isinstance(pins["nbs"].get("version"), str) and bool(pins["nbs"]["version"]), "Invalid NBS source identity pin")
    return pins, digest(raw)


def read_staging(directory: Path, pin: dict) -> tuple[list[dict], dict, dict]:
    # The independently supplied release checksum is verified before its child
    # hashes are trusted. A rewritten payload plus self-reported hashes fails.
    manifest_raw = read_bytes(directory / "manifest.json", MAX_JSON, pin["manifestSha256"])
    release = parse_json(manifest_raw)
    require(isinstance(release, dict) and release.get("schemaVersion") == 1
            and release.get("contract") == "mtaa-nbs-ward-staging-v1"
            and release.get("activationAllowed") is False, "Unsupported or activated NBS staging release")
    source = release.get("source", {})
    require(all(source.get(key) == pin[field] for key, field in
                (("archiveSha256", "archiveSha256"), ("namespace", "namespace"), ("version", "version"))),
            "NBS staging release does not match the pinned source")
    names = {"staged.ndjson", "quarantine.ndjson", "audit.json", "scope-code-issues.json"}
    hashes = release.get("outputSha256", {})
    require(isinstance(hashes, dict) and set(hashes) == names, "Unexpected NBS staging inventory")
    verified = {name: read_bytes(directory / name, MAX_NDJSON if name.endswith(".ndjson") else MAX_JSON, hashes[name])
                for name in sorted(names)}
    audit = parse_json(verified["audit.json"])
    scope_issues = parse_json(verified["scope-code-issues.json"])
    require(isinstance(audit, dict) and isinstance(scope_issues, dict), "NBS staging audit must contain objects")
    records, seen, source_rows = [], set(), set()
    counts = Counter()
    for name, expected_status in (("staged.ndjson", "staging_unverified"), ("quarantine.ndjson", "quarantined")):
        for line in verified[name].decode("utf-8").splitlines():
            require(bool(line.strip()), "Blank NBS staging record")
            row = parse_json(line)
            require(isinstance(row, dict) and row.get("status") == expected_status, "NBS record disposition mismatch")
            require(row.get("kind") in ("statistical_ward", "statistical_shehia")
                    and row.get("existingPlaceId") is None and row.get("locationUuid") is None
                    and row.get("activationAllowed") is False, "Expected unassigned statistical source features")
            components, attributes = row.get("sourceComponents", {}), row.get("sourceAttributes", {})
            require(isinstance(components, dict) and set(components) == set(LEVELS)
                    and isinstance(attributes, dict), "Missing NBS source context")
            for level in LEVELS:
                part = components[level]
                require(isinstance(part, dict) and set(part) == {"code", "name"}
                        and all(isinstance(part[field], str) for field in ("code", "name")), "Invalid NBS code/name component")
                require(part["code"] == attributes.get(level + "_code")
                        and part["name"] == attributes.get(level + "_name"), "NBS source attributes disagree with components")
            identity = digest(canonical([source["namespace"], source["version"], source["archiveSha256"],
                                         [attributes[key] for key in CODE_FIELDS]]).encode())
            require(row.get("id") == source["namespace"] + ":feature:" + identity and row["id"] not in seen,
                    "Duplicate or invalid source-scoped feature identity")
            seen.add(row["id"])
            feature, geometry = row.get("sourceFeature", {}), row.get("geometryReference", {})
            require(isinstance(feature, dict) and isinstance(geometry, dict)
                    and feature.get("archiveSha256") == source["archiveSha256"]
                    and feature.get("version") == source["version"]
                    and geometry.get("archiveSha256") == source["archiveSha256"]
                    and geometry.get("crs") == "EPSG:3395" and geometry.get("unit") == "metre",
                    "Missing or conflicting source/geometry provenance")
            number = feature.get("rowNumber")
            require(type(number) is int and number > 0 and number not in source_rows
                    and geometry.get("recordNumber") == number, "Invalid source record provenance/order")
            source_rows.add(number)
            if expected_status == "quarantined":
                require(isinstance(row.get("reasons"), list) and row["reasons"]
                        and all(isinstance(reason, str) and reason for reason in row["reasons"]), "Missing source quarantine reasons")
            records.append(row)
            counts[expected_status] += 1
    require(counts["staging_unverified"] == audit.get("stagedFeatures") == pin["stagedFeatures"]
            and counts["quarantined"] == audit.get("quarantinedFeatures") == pin["quarantinedFeatures"]
            and len(records) == audit.get("observed", {}).get("features") == pin["features"], "NBS staging count mismatch")
    require(source_rows == set(range(1, len(records) + 1)), "NBS source rows are incomplete")
    provenance = {"manifestSha256": digest(manifest_raw), "source": source, "sourceRights": release.get("sourceRights"),
                  "outputSha256": hashes, "audit": audit, "scopeCodeIssues": scope_issues}
    return sorted(records, key=lambda row: row["id"]), provenance, release


def read_reference(path: Path, retirements_path: Path, pins: dict) -> tuple[dict, dict]:
    raw = read_bytes(path, MAX_JSON, pins["reference"]["sha256"])
    reference = parse_json(raw)
    require(isinstance(reference, dict) and isinstance(reference.get("metadata"), dict), "Invalid reference snapshot")
    metadata = reference["metadata"]
    require(metadata.get("country") == "TZ" and metadata.get("version") == pins["reference"]["version"],
            "Reference country/version differs from its pin")
    seen, index = set(), {}
    for collection in ("regions", "councils", "wards"):
        values = reference.get(collection)
        require(isinstance(values, list), "Missing reference collection: " + collection)
        index[collection] = {}
        for row in values:
            require(isinstance(row, dict) and all(isinstance(row.get(field), str) and row[field].strip()
                    for field in ("id", "name")), "Invalid reference name or identifier")
            require(row["id"] not in seen, "Duplicate reference identifier")
            seen.add(row["id"])
            index[collection][row["id"]] = row
    require(all(row.get("regionId") in index["regions"] for row in index["councils"].values()), "Unknown reference parent region")
    require(all(row.get("councilId") in index["councils"] and row.get("kind") in ("ward", "shehia")
                for row in index["wards"].values()), "Unknown reference parent council or feature kind")
    actual_counts = {key: len(index[key]) for key in ("regions", "councils", "wards")}
    require(actual_counts == pins["reference"]["counts"], "Reference collection counts differ from pins")
    retirement_raw = read_bytes(retirements_path, MAX_JSON, pins["retirements"]["sha256"])
    overlay = parse_json(retirement_raw)
    require(isinstance(overlay, dict) and overlay.get("schemaVersion") == 1
            and overlay.get("dataVersion") == pins["retirements"]["dataVersion"], "Unsupported retirement overlay")
    source = overlay.get("sourceSnapshot", {})
    require(source.get("sha256") == digest(raw) and source.get("version") == metadata["version"],
            "Retirement overlay is bound to a different source snapshot")
    serialized = json.dumps(reference, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    require(source.get("serializedSha256") == digest(serialized), "Retirement serialized-source checksum mismatch")
    retired, evidence = {}, overlay.get("evidence", {})
    require(isinstance(evidence, dict) and isinstance(overlay.get("retiredPlaces"), list), "Invalid retirement evidence")
    for entry in overlay["retiredPlaces"]:
        require(isinstance(entry, dict), "Invalid retirement entry")
        identity = entry.get("id")
        original = index["wards"].get(identity)
        require(original is not None and identity not in retired
                and all(entry.get(field) == original[field] for field in ("name", "kind", "councilId")),
                "Retirement does not identify an exact original reference feature")
        require(entry.get("replacementId") is None and isinstance(entry.get("reason"), str) and entry["reason"],
                "Retirements cannot redirect or replace existing identifiers")
        links = entry.get("evidence")
        require(isinstance(links, list) and links and all(key in evidence for key in links), "Missing retirement evidence links")
        for key in links:
            item = evidence[key]
            require(isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"].startswith("https://")
                    and isinstance(item.get("sha256"), str) and bool(SHA256.fullmatch(item["sha256"])),
                    "Retirement evidence requires a URL and source checksum")
        retired[identity] = entry
    require(len(retired) == pins["retirements"]["retiredPlaces"], "Retirement count differs from pin")
    index["retired"] = retired
    index["activeWards"] = {key: row for key, row in index["wards"].items() if key not in retired}
    require(len(index["activeWards"]) == pins["retirements"]["activeFeatures"], "Effective reference count differs from pin")
    provenance = {"sha256": digest(raw), "metadata": metadata, "rawCounts": actual_counts,
                  "retirementsSha256": digest(retirement_raw), "dataVersion": overlay["dataVersion"],
                  "retiredPlaces": len(retired), "activeFeatures": len(index["activeWards"]), "retirementEvidence": evidence}
    return index, provenance


def council_key(row: dict) -> tuple[str, ...]:
    return tuple(row["sourceComponents"][level]["code"] for level in COUNCIL_CODES)


def source_path(row: dict) -> dict:
    components = row["sourceComponents"]
    return {"region": components["reg"]["name"], "district": components["dist"]["name"],
            "council": components["counc"]["name"], "constituency": components["const"]["name"],
            "division": components["div"]["name"], "name": components["ward"]["name"],
            "kind": "shehia" if row["kind"] == "statistical_shehia" else "ward"}


def reference_path(row: dict, reference: dict) -> dict:
    council = reference["councils"][row["councilId"]]
    region = reference["regions"][council["regionId"]]
    return {"id": row["id"], "name": row["name"], "kind": row["kind"],
            "councilId": council["id"], "council": council["name"], "regionId": region["id"], "region": region["name"]}


def read_aliases(path: Path, pins: dict, source_rows: list[dict], reference: dict) -> tuple[dict, dict]:
    raw = read_bytes(path, MAX_JSON, pins["aliases"]["sha256"])
    registry = parse_json(raw)
    require(isinstance(registry, dict) and registry.get("schemaVersion") == 1
            and registry.get("contract") == "mtaa-nbs-reference-review-aliases-v1"
            and registry.get("archiveSha256") == pins["nbs"]["archiveSha256"]
            and registry.get("referenceSha256") == pins["reference"]["sha256"]
            and registry.get("retirementsSha256") == pins["retirements"]["sha256"]
            and isinstance(registry.get("aliases"), list), "Alias registry does not match the pinned inputs")
    groups, features, region_names = defaultdict(list), {row["id"]: row for row in source_rows}, defaultdict(list)
    for row in source_rows:
        groups[council_key(row)].append(row)
    for region in reference["regions"].values():
        region_names[normalized(region["name"])].append(region["id"])
    aliases, ids = {"councils": {}, "wards": {}}, set()
    for entry in registry["aliases"]:
        require(isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"] and entry["id"] not in ids,
                "Alias IDs must be nonempty and unique")
        ids.add(entry["id"])
        require(entry.get("scope") == "review_candidates_only" and entry.get("reviewState") == "pending_review"
                and isinstance(entry.get("rationale"), str) and entry["rationale"].strip(), "Alias requires explicit review scope and rationale")
        evidence = entry.get("evidence")
        require(isinstance(evidence, dict) and evidence.get("sourceArchiveSha256") == pins["nbs"]["archiveSha256"]
                and evidence.get("referenceSha256") == pins["reference"]["sha256"]
                and isinstance(evidence.get("urls"), list) and evidence["urls"]
                and all(isinstance(url, str) and url.startswith("https://") for url in evidence["urls"]),
                "Alias requires independently pinned source/reference evidence and URLs")
        if entry.get("level") == "council":
            codes = entry.get("sourceCodes")
            require(isinstance(codes, list) and len(codes) == 3 and all(isinstance(value, str) for value in codes), "Invalid council alias source scope")
            key = tuple(codes)
            members = groups.get(key, [])
            target = reference["councils"].get(entry.get("referenceId"))
            require(members and key not in aliases["councils"] and target is not None, "Unknown or repeated council alias scope")
            paths = {(source_path(row)["region"], source_path(row)["council"]) for row in members}
            require(len(paths) == 1 and list(next(iter(paths))) == entry.get("sourceNames"), "Council alias source literals differ from staged source")
            region_name, council_name = next(iter(paths))
            target_region = reference["regions"][target["regionId"]]
            require(entry.get("referenceNames") == [target_region["name"], target["name"]]
                    and region_names[normalized(region_name)] == [target_region["id"]], "Council alias target/region differs from reference")
            exact = [row for row in reference["councils"].values()
                     if row["regionId"] == target_region["id"] and normalized(row["name"]) == normalized(council_name)]
            require(not exact, "Council alias cannot override an exact parent-path match")
            available_rows = {row["sourceFeature"]["rowNumber"] for row in members}
            aliases["councils"][key] = entry
        elif entry.get("level") == "ward":
            key = entry.get("sourceFeatureId")
            member = features.get(key)
            target = reference["activeWards"].get(entry.get("referenceId"))
            require(member is not None and key not in aliases["wards"] and target is not None, "Unknown, retired or repeated ward alias")
            require(entry.get("sourcePath") == source_path(member) and entry.get("referencePath") == reference_path(target, reference),
                    "Ward alias literals differ from the pinned source/reference paths")
            require(normalized(member["sourceComponents"]["ward"]["name"]) != normalized(target["name"]),
                    "Ward alias cannot replace an exact-name comparison")
            available_rows = {member["sourceFeature"]["rowNumber"]}
            aliases["wards"][key] = entry
        else:
            raise ReconciliationError("Unsupported alias level")
        rows = evidence.get("sourceRows")
        require(isinstance(rows, list) and rows and all(type(number) is int and number in available_rows for number in rows),
                "Alias evidence does not identify source rows in its exact scope")
    return aliases, {"sha256": digest(raw), "aliases": len(ids), "contract": registry["contract"]}


def compare(source_rows: list[dict], reference: dict, aliases: dict) -> tuple[dict, dict]:
    regions_by_name, councils_by_path = defaultdict(list), defaultdict(list)
    wards_by_path, retired_by_path, wards_by_region_name = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in reference["regions"].values():
        regions_by_name[normalized(row["name"])].append(row["id"])
    for row in reference["councils"].values():
        councils_by_path[(row["regionId"], normalized(row["name"]))].append(row["id"])
    for collection, destination in ((reference["activeWards"], wards_by_path),
                                    ({key: reference["wards"][key] for key in reference["retired"]}, retired_by_path)):
        for row in collection.values():
            destination[(row["councilId"], row["kind"], normalized(row["name"]))].append(row["id"])
    for row in reference["activeWards"].values():
        region_id = reference["councils"][row["councilId"]]["regionId"]
        wards_by_region_name[(region_id, row["kind"], normalized(row["name"]))].append(row["id"])
    source_groups, source_name_groups = defaultdict(list), defaultdict(list)
    for row in source_rows:
        source_groups[council_key(row)].append(row)
        path = source_path(row)
        source_name_groups[(council_key(row), path["kind"], normalized(path["name"]))].append(row["id"])
    council_reviews, council_index = [], {}
    for codes, members in sorted(source_groups.items()):
        region_names = sorted({row["sourceComponents"]["reg"]["name"] for row in members})
        council_names = sorted({row["sourceComponents"]["counc"]["name"] for row in members})
        region_ids = sorted({identity for name in region_names for identity in regions_by_name[normalized(name)]})
        candidate_ids, alias_ids = [], []
        if len(region_names) != 1 or len(council_names) != 1:
            status = "ambiguous_source_parent_name"
        elif not region_ids:
            status = "unmatched_region"
        elif len(region_ids) > 1:
            status = "ambiguous_reference_region"
        else:
            candidate_ids = sorted(councils_by_path[(region_ids[0], normalized(council_names[0]))])
            if not candidate_ids and codes in aliases["councils"]:
                alias = aliases["councils"][codes]
                candidate_ids, alias_ids = [alias["referenceId"]], [alias["id"]]
                status = "explicit_council_alias_candidate"
            else:
                status = "exact_parent_path_candidate" if len(candidate_ids) == 1 else (
                    "ambiguous_reference_council" if candidate_ids else "unmatched_council")
        review = {"sourceCodes": list(codes), "sourceRegionNames": region_names, "sourceCouncilNames": council_names,
                  "sourceFeatures": len(members), "sourceQuarantinedFeatures": sum(row["status"] == "quarantined" for row in members),
                  "regionCandidateIds": region_ids, "candidateReferenceCouncilIds": candidate_ids,
                  "matchStatus": status, "aliasEvidenceIds": alias_ids, "reviewState": "pending_review", "selectedReferenceId": None}
        council_reviews.append(review)
        council_index[codes] = review
    source_scopes_by_council = defaultdict(list)
    for parent in council_reviews:
        for identity in parent["candidateReferenceCouncilIds"]:
            source_scopes_by_council[identity].append(parent["sourceCodes"])
    for parent in council_reviews:
        candidate_ids = parent["candidateReferenceCouncilIds"]
        parent["sameReferenceCouncilSourceScopes"] = sorted(
            scope for identity in candidate_ids for scope in source_scopes_by_council[identity])
        if len(candidate_ids) == 1 and len(source_scopes_by_council[candidate_ids[0]]) > 1:
            parent["matchStatus"] = "ambiguous_source_council_scope"
    source_reviews, by_reference, hints_by_reference, correlation = [], defaultdict(list), defaultdict(list), defaultdict(lambda: defaultdict(set))
    for row in sorted(source_rows, key=lambda item: item["id"]):
        path, codes = source_path(row), council_key(row)
        parent = council_index[codes]
        candidates, retired = set(), set()
        for council_id in parent["candidateReferenceCouncilIds"]:
            key = (council_id, path["kind"], normalized(path["name"]))
            candidates.update(wards_by_path[key])
            retired.update(retired_by_path[key])
        alias_ids = list(parent["aliasEvidenceIds"])
        ward_alias = aliases["wards"].get(row["id"])
        if ward_alias is not None:
            target = reference["activeWards"][ward_alias["referenceId"]]
            require(not candidates and target["councilId"] in parent["candidateReferenceCouncilIds"]
                    and target["kind"] == path["kind"], "Ward alias cannot override a match, cross a parent or change kind")
            candidates.add(target["id"])
            alias_ids.append(ward_alias["id"])
        peers = sorted(source_name_groups[(codes, path["kind"], normalized(path["name"]))])
        if not parent["candidateReferenceCouncilIds"]:
            status = parent["matchStatus"]
        elif parent["matchStatus"] == "ambiguous_source_council_scope":
            status = "ambiguous_source_council_scope"
        elif len(parent["candidateReferenceCouncilIds"]) > 1:
            status = "ambiguous_reference_council"
        elif len(candidates) > 1:
            status = "ambiguous_reference_path"
        elif candidates and len(peers) > 1:
            status = "ambiguous_source_path"
        elif candidates:
            status = "explicit_alias_path_candidate" if alias_ids else "exact_parent_path_candidate"
        else:
            status = "retired_reference_only" if retired else "unmatched_feature_name"
        region_evidence = set()
        if len(parent["regionCandidateIds"]) == 1:
            region_evidence.update(wards_by_region_name[(parent["regionCandidateIds"][0], path["kind"], normalized(path["name"]))])
        hints = sorted(region_evidence - candidates)
        for identity in region_evidence:
            correlation[codes][reference["activeWards"][identity]["councilId"]].add((row["id"], identity))
        record = {"sourceFeatureId": row["id"], "sourceCodes": {level: row["sourceComponents"][level]["code"] for level in LEVELS},
                  "sourcePath": path, "sourceStatus": row["status"], "sourceQuarantineReasons": sorted(row.get("reasons", [])),
                  "sourceFeature": row["sourceFeature"], "geometryReference": row["geometryReference"],
                  "matchStatus": status, "candidateReferenceIds": sorted(candidates), "retiredReferenceIds": sorted(retired),
                  "aliasEvidenceIds": sorted(alias_ids), "sameSourcePathFeatureIds": peers,
                  "sameNameInRegionReviewHints": [reference_path(reference["activeWards"][identity], reference) for identity in hints],
                  "hintsAreAssignments": False, "selectedReferenceId": None, "locationUuid": None,
                  "reviewState": "source_quarantined" if row["status"] == "quarantined" else "pending_review",
                  "activationAllowed": False, "crosswalkReviewEligible": False}
        source_reviews.append(record)
        for identity in candidates:
            by_reference[identity].append(row["id"])
        for identity in hints:
            hints_by_reference[identity].append(row["id"])
    for row in source_reviews:
        candidates = row["candidateReferenceIds"]
        if len(candidates) == 1 and len(by_reference[candidates[0]]) > 1 and row["matchStatus"] in (
                "exact_parent_path_candidate", "explicit_alias_path_candidate"):
            row["matchStatus"] = "ambiguous_source_to_reference"
        row["crosswalkReviewEligible"] = (row["sourceStatus"] == "staging_unverified"
            and row["matchStatus"] in ("exact_parent_path_candidate", "explicit_alias_path_candidate")
            and len(candidates) == 1 and len(by_reference[candidates[0]]) == 1)
    source_by_id = {row["sourceFeatureId"]: row for row in source_reviews}
    reference_reviews = []
    for identity, row in sorted(reference["activeWards"].items()):
        matches = sorted(by_reference[identity])
        if not matches:
            status = "no_source_path_candidate"
        elif len(matches) > 1:
            status = "multiple_source_candidates"
        elif source_by_id[matches[0]]["sourceStatus"] == "quarantined":
            status = "source_quarantined"
        elif source_by_id[matches[0]]["crosswalkReviewEligible"]:
            status = "single_path_candidate"
        else:
            status = "source_path_ambiguous"
        reference_reviews.append({"reference": reference_path(row, reference), "matchStatus": status,
                                  "candidateSourceFeatureIds": matches, "sameNameInRegionReviewHintSourceIds": sorted(hints_by_reference[identity]),
                                  "existingIdPreserved": True, "selectedSourceFeatureId": None, "activationAllowed": False})
    for review in council_reviews:
        codes = tuple(review["sourceCodes"])
        review["sameNameInRegionEvidence"] = [{"referenceCouncilId": key, "referenceCouncilName": reference["councils"][key]["name"],
            "sourceFeatureCount": len({pair[0] for pair in pairs}), "referenceFeatureCount": len({pair[1] for pair in pairs}),
            "namePairCount": len(pairs), "assignmentAllowed": False} for key, pairs in sorted(correlation[codes].items())]
    reference_councils = []
    for identity, council in sorted(reference["councils"].items()):
        candidates = [row for row in council_reviews if identity in row["candidateReferenceCouncilIds"]]
        count = sum(row["councilId"] == identity for row in reference["activeWards"].values())
        reference_councils.append({"referenceId": identity, "name": council["name"], "regionId": council["regionId"],
            "activeReferenceFeatures": count, "candidateSourceCouncilCodes": [row["sourceCodes"] for row in candidates],
            "candidateSourceFeatureCount": sum(row["sourceFeatures"] for row in candidates),
            "sourceMinusReferenceFeatureCount": sum(row["sourceFeatures"] for row in candidates) - count if len(candidates) == 1 else None,
            "existingIdPreserved": True, "selectedSourceCouncilCodes": None})
    retired_reviews = [{"retirement": reference["retired"][identity], "reference": reference_path(reference["wards"][identity], reference),
                        "exactSourceNameEvidenceIds": sorted(row["sourceFeatureId"] for row in source_reviews if identity in row["retiredReferenceIds"]),
                        "selectable": False, "replacementId": None} for identity in sorted(reference["retired"])]
    source_discrepancies = [{"side": "nbs", "sourceFeatureId": row["sourceFeatureId"], "sourcePath": row["sourcePath"],
                            "sourceStatus": row["sourceStatus"], "matchStatus": row["matchStatus"],
                            "candidateReferenceIds": row["candidateReferenceIds"], "sourceQuarantineReasons": row["sourceQuarantineReasons"],
                            "reviewHintReferenceIds": [hint["id"] for hint in row["sameNameInRegionReviewHints"]]}
                           for row in source_reviews if not row["crosswalkReviewEligible"]]
    reference_discrepancies = [{"side": "reference", **row} for row in reference_reviews if row["matchStatus"] != "single_path_candidate"]
    eligible_count = sum(row["crosswalkReviewEligible"] for row in source_reviews)
    council_pair_count = sum(row["matchStatus"] in ("exact_parent_path_candidate", "explicit_council_alias_candidate")
                             for row in council_reviews)
    region_reviews = []
    for identity, region in sorted(reference["regions"].items()):
        source_parents = [row for row in council_reviews if row["regionCandidateIds"] == [identity]]
        target_councils = {key for key, row in reference["councils"].items() if row["regionId"] == identity}
        target_features = sum(row["councilId"] in target_councils for row in reference["activeWards"].values())
        source_features = sum(row["sourceFeatures"] for row in source_parents)
        region_reviews.append({"referenceRegionId": identity, "name": region["name"],
            "sourceCouncilsInExactRegionNameScope": len(source_parents), "referenceCouncils": len(target_councils),
            "sourceFeaturesInExactRegionNameScope": source_features, "activeReferenceFeatures": target_features,
            "sourceMinusReferenceCouncils": len(source_parents) - len(target_councils),
            "sourceMinusActiveReferenceFeatures": source_features - target_features})
    audit = {"sourceFeatures": len(source_rows), "sourceStagedFeatures": sum(row["status"] == "staging_unverified" for row in source_rows),
        "sourceQuarantinedFeatures": sum(row["status"] == "quarantined" for row in source_rows),
        "sourceFeatureKinds": dict(sorted(Counter(source_path(row)["kind"] for row in source_rows).items())),
        "rawReferenceFeatures": len(reference["wards"]), "retiredReferenceFeatures": len(reference["retired"]),
        "activeReferenceFeatures": len(reference["activeWards"]),
        "activeReferenceFeatureKinds": dict(sorted(Counter(row["kind"] for row in reference["activeWards"].values()).items())),
        "sourceCouncils": len(council_reviews),
        "referenceCouncils": len(reference_councils), "sourceMinusActiveReferenceFeatures": len(source_rows) - len(reference["activeWards"]),
        "sourceMinusReferenceCouncils": len(council_reviews) - len(reference_councils),
        "sourceMatchStatusCounts": dict(sorted(Counter(row["matchStatus"] for row in source_reviews).items())),
        "referenceMatchStatusCounts": dict(sorted(Counter(row["matchStatus"] for row in reference_reviews).items())),
        "sourceCouncilMatchStatusCounts": dict(sorted(Counter(row["matchStatus"] for row in council_reviews).items())),
        "unambiguousNonquarantinedReviewPairs": eligible_count,
        "unambiguousReviewCouncilPairs": council_pair_count,
        "sourceCouncilsOutsideUnambiguousReviewPairs": len(council_reviews) - council_pair_count,
        "referenceCouncilsOutsideUnambiguousReviewPairs": len(reference_councils) - council_pair_count,
        "sourceFeaturesOutsideUnambiguousReviewPairs": len(source_rows) - eligible_count,
        "activeReferenceFeaturesOutsideUnambiguousReviewPairs": len(reference["activeWards"]) - eligible_count,
        "countDeltaExplanation": "Both sides retain every row. Unambiguous nonquarantined one-to-one review pairs cancel; the two remaining feature totals differ by the same net coverage delta.",
        "candidateEdges": sum(len(row["candidateReferenceIds"]) for row in source_reviews),
        "existingIdentifiersChanged": 0, "uuidAssignments": 0, "parentAssignments": 0, "activationAllowed": False}
    outputs = {"source-review.ndjson": source_reviews, "reference-review.ndjson": reference_reviews,
               "retired-reference.ndjson": retired_reviews, "discrepancies.ndjson": source_discrepancies + reference_discrepancies,
               "council-review.json": {"regions": region_reviews, "sourceCouncils": council_reviews, "referenceCouncils": reference_councils,
                                       "sameNameEvidenceIsAssignment": False}, "audit.json": audit}
    return outputs, audit


def publish(output: Path, staging: Path, inputs: tuple[Path, ...], files: dict, provenance: dict) -> None:
    output = output.resolve()
    require(not output.is_relative_to(ROOT) and not output.is_relative_to(staging.resolve())
            and output not in {path.resolve() for path in inputs}, "Output must be outside the checkout and input locations")
    require(not output.exists(), "Output already exists; use a new directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".nbs-reference-review-", dir=output.parent))
    try:
        for name, value in sorted(files.items()):
            text = "".join(canonical(row) + "\n" for row in value) if name.endswith(".ndjson") else canonical(value) + "\n"
            (temporary / name).write_text(text, encoding="utf-8", newline="\n")
        release = {"schemaVersion": 1, "contract": "mtaa-nbs-reference-review-v1", "normalization": NORMALIZATION,
                   "matching": "Exact region/council/kind/name paths or literal pinned review aliases; same-name region evidence is not a crosswalk",
                   "inputs": provenance, "existingIdentifiersChanged": 0, "activationAllowed": False,
                   "outputSha256": {name: digest((temporary / name).read_bytes()) for name in sorted(files)}}
        (temporary / "manifest.json").write_text(canonical(release) + "\n", encoding="utf-8", newline="\n")
        output.mkdir()
        linked = []
        try:
            for name in (*sorted(files), "manifest.json"):
                os.link(temporary / name, output / name)
                linked.append(name)
        except BaseException:
            for name in linked:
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


def run_review(staging: Path, reference_path: Path, retirements_path: Path, output: Path,
               pins_path: Path = DEFAULT_PINS, aliases_path: Path = DEFAULT_ALIASES) -> dict:
    pins, pins_sha = load_pins(pins_path)
    records, nbs_provenance, _ = read_staging(staging, pins["nbs"])
    reference, reference_provenance = read_reference(reference_path, retirements_path, pins)
    aliases, alias_provenance = read_aliases(aliases_path, pins, records, reference)
    outputs, audit = compare(records, reference, aliases)
    publish(output, staging, (reference_path, retirements_path, pins_path, aliases_path), outputs,
            {"pinsManifestSha256": pins_sha, "nbs": nbs_provenance, "reference": reference_provenance, "aliases": alias_provenance})
    return audit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--retirements", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pins", type=Path, default=DEFAULT_PINS)
    parser.add_argument("--aliases", type=Path, default=DEFAULT_ALIASES)
    args = parser.parse_args()
    try:
        report = run_review(args.staging, args.reference, args.retirements, args.output, args.pins, args.aliases)
    except (ReconciliationError, OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"NBS reference comparison stopped: {exc}\n")
    print(canonical(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
