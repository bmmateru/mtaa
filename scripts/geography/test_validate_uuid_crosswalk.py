"""Synthetic review-contract tests; never connect to a database or a website."""

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import validate_uuid_crosswalk as gate


SOURCE_ID = "10000000-0000-4000-8000-000000000001"
OTHER_ID = "10000000-0000-4000-8000-000000000002"
REVIEWER = "20000000-0000-4000-8000-000000000001"
PROJECT = "abcdefghijklmnopqrst"
NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def sha(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def fixtures():
    # Distinct same-named wards intentionally share display names, not parents.
    catalog = {
        "metadata": {"country": "TZ", "version": "synthetic-review-v1"},
        "regions": [{"id": "r:one", "name": "Fixture Region"}],
        "councils": [
            {"id": "c:one", "regionId": "r:one", "name": "First Council"},
            {"id": "c:two", "regionId": "r:one", "name": "Second Council"},
        ],
        "wards": [
            {"id": "w:one", "councilId": "c:one", "name": "Same Name", "kind": "ward"},
            {"id": "w:two", "councilId": "c:two", "name": "Same Name", "kind": "ward"},
            {"id": "s:one", "councilId": "c:two", "name": "Fixture Shehia", "kind": "shehia"},
        ],
    }
    row = {"id": SOURCE_ID, "name": "Same Name", "region": "Fixture Region",
           "district": "Legacy Postal District", "ward": None, "latitude": None, "longitude": None}
    revision = gate.location_fingerprint(row)
    source = {"contract": gate.SNAPSHOT,
              "source": {"system": "makazi", "projectRef": PROJECT, "relation": "public.locations"},
              "capturedAt": "2026-12-02T11:00:00Z", "rows": [{"id": SOURCE_ID, "revisionSha256": revision}]}
    crosswalk = {
        "contract": gate.CONTRACT,
        "source": {**source["source"], "snapshotSha256": sha(source)},
        "catalog": {"version": "synthetic-review-v1", "sha256": sha(catalog)},
        "entries": [{"sourceId": SOURCE_ID, "sourceRevisionSha256": revision,
                     "catalogPlaceId": "w:one", "catalogPath": ["r:one", "c:one", "w:one"],
                     "relationship": "within",
                     "review": {"status": "verified", "evidenceRef": "synthetic:review/1",
                                "reviewerId": REVIEWER, "reviewedAt": "2026-12-02T11:30:00Z"}}],
    }
    return catalog, source, crosswalk, row


class ReviewContractTests(unittest.TestCase):
    def setUp(self):
        self.catalog, self.source, self.crosswalk, self.row = fixtures()

    def validate(self, **overrides):
        kwargs = {"source_sha256": sha(self.source), "catalog_sha256": sha(self.catalog),
                  "crosswalk_sha256": sha(self.crosswalk), "project_ref": PROJECT, "as_of": NOW}
        kwargs.update(overrides)
        return gate.validate_crosswalk(self.crosswalk, self.source, self.catalog, **kwargs)

    def assert_invalid(self, code, **overrides):
        with self.assertRaisesRegex(gate.CrosswalkError, "^" + code + "$"):
            self.validate(**overrides)

    def test_valid_declared_review_is_reported_but_cannot_activate(self):
        report = self.validate()
        self.assertEqual(report["status"], "structurally_valid_for_review")
        self.assertEqual(report["declaredReviewStatusCounts"], {"pending": 0, "verified": 1, "rejected": 0})
        self.assertFalse(report["activationAllowed"])
        self.assertFalse(report["reviewEvidenceAuthenticated"])
        rendered = json.dumps(report)
        for private in (SOURCE_ID, REVIEWER, "synthetic:review/1", "w:one", "latitude", "longitude"):
            self.assertNotIn(private, rendered)

    def test_same_names_require_the_selected_full_parent_path(self):
        self.crosswalk["entries"][0]["catalogPlaceId"] = "w:two"
        self.assert_invalid("catalog_path_mismatch")

    def test_second_same_named_ward_works_only_with_explicit_complete_path(self):
        self.crosswalk["entries"][0].update(catalogPlaceId="w:two", catalogPath=["r:one", "c:two", "w:two"])
        self.assertEqual(self.validate()["crosswalkEntries"], 1)

    def test_shehia_kind_and_parent_chain_are_preserved(self):
        self.crosswalk["entries"][0].update(catalogPlaceId="s:one", catalogPath=["r:one", "c:two", "s:one"])
        self.assertEqual(self.validate()["crosswalkEntries"], 1)

    def test_display_names_and_legacy_postal_district_do_not_select_a_target(self):
        self.crosswalk["entries"][0].update(catalogPlaceId="Same Name", catalogPath=["Fixture Region", "Legacy Postal District", "Same Name"])
        self.assert_invalid("unknown_catalog_place")

    def test_unknown_source_uuid_is_not_imported(self):
        self.crosswalk["entries"][0]["sourceId"] = OTHER_ID
        self.assert_invalid("unknown_source_uuid")

    def test_duplicate_mapping_is_ambiguous_even_if_one_is_pending(self):
        duplicate = deepcopy(self.crosswalk["entries"][0])
        duplicate.update(catalogPlaceId=None, catalogPath=[], relationship=None)
        duplicate["review"] = dict(status="pending", evidenceRef=None, reviewerId=None, reviewedAt=None)
        self.crosswalk["entries"].append(duplicate)
        self.assert_invalid("ambiguous_source_uuid")

    def test_duplicate_source_uuid_is_rejected_before_mapping(self):
        self.source["rows"].append(deepcopy(self.source["rows"][0]))
        self.assert_invalid("duplicate_source_uuid")

    def test_mutation_of_any_geographic_field_invalidates_its_review(self):
        changes = {"name": "Renamed", "region": "New Region", "district": "New District",
                   "ward": "New Ward", "latitude": -6.7, "longitude": 39.2}
        for key, value in changes.items():
            with self.subTest(field=key):
                changed = {**self.row, key: value}
                self.source["rows"][0]["revisionSha256"] = gate.location_fingerprint(changed)
                self.crosswalk["source"]["snapshotSha256"] = sha(self.source)
                self.assert_invalid("stale_source_revision")

    def test_unrelated_project_or_relation_cannot_reuse_uuid(self):
        for key, value in (("projectRef", "zyxwvutsrqponmlkjihg"), ("relation", "public.listings"), ("system", "hama")):
            with self.subTest(binding=key):
                original = self.source["source"][key]
                self.source["source"][key] = value
                self.assert_invalid("source_binding_mismatch")
                self.source["source"][key] = original

    def test_crosswalk_cannot_change_its_bound_snapshot(self):
        self.crosswalk["source"]["snapshotSha256"] = "0" * 64
        self.assert_invalid("crosswalk_source_mismatch")

    def test_stale_catalog_version_and_changed_content_are_rejected(self):
        self.crosswalk["catalog"]["version"] = "old"
        self.assert_invalid("crosswalk_catalog_mismatch")
        self.crosswalk["catalog"]["version"] = "synthetic-review-v1"
        self.catalog["wards"][0]["name"] = "A later official name"
        self.assert_invalid("crosswalk_catalog_mismatch")

    def test_verified_status_needs_evidence_reviewer_and_valid_time(self):
        review = self.crosswalk["entries"][0]["review"]
        for key, value, code in (("evidenceRef", " ", "missing_review_evidence"),
                                 ("reviewerId", "someone", "invalid_reviewer"),
                                 ("reviewedAt", "2026-02-30T00:00:00Z", "invalid_timestamp"),
                                 ("reviewedAt", "2026-12-03T00:00:00Z", "future_review"),
                                 ("reviewedAt", "2026-12-02T11:30:00", "invalid_timestamp")):
            with self.subTest(field=key, value=value):
                original = review[key]
                review[key] = value
                self.assert_invalid(code)
                review[key] = original

    def test_verified_target_cannot_be_missing(self):
        self.crosswalk["entries"][0].update(catalogPlaceId=None, catalogPath=[], relationship=None)
        self.assert_invalid("missing_reviewed_target")

    def test_unresolved_input_remains_pending_and_partial_coverage_is_explicit(self):
        self.source["rows"].append({"id": OTHER_ID, "revisionSha256": "b" * 64})
        self.crosswalk["source"]["snapshotSha256"] = sha(self.source)
        self.crosswalk["entries"][0].update(catalogPlaceId=None, catalogPath=[], relationship=None,
            review=dict(status="pending", evidenceRef=None, reviewerId=None, reviewedAt=None))
        report = self.validate()
        self.assertEqual(report["scope"], "supplied_snapshot_only")
        self.assertEqual(report["sourceRowsWithoutEntry"], 1)
        self.assertEqual(report["declaredReviewStatusCounts"]["pending"], 1)
        self.assertEqual(report["declaredReviewStatusCounts"]["verified"], 0)

    def test_generated_candidate_contract_is_not_an_approved_crosswalk(self):
        self.crosswalk["contract"] = "administrative_name_review_candidates"
        self.assert_invalid("unsupported_crosswalk_contract")

    def test_arbitrary_coordinates_and_activation_fields_are_rejected(self):
        for field in ("coordinates", "activationAllowed", "officialId"):
            with self.subTest(field=field):
                self.crosswalk["entries"][0][field] = True
                self.assert_invalid("invalid_fields")
                del self.crosswalk["entries"][0][field]

    def test_catalog_duplicate_or_broken_parent_is_rejected(self):
        self.catalog["wards"].append(deepcopy(self.catalog["wards"][0]))
        self.assert_invalid("duplicate_catalog_id")
        self.catalog["wards"].pop()
        self.catalog["wards"][0]["councilId"] = "r:one"
        self.assert_invalid("invalid_catalog_parent")

    def test_fingerprint_preserves_source_text_and_rejects_incomplete_or_nonfinite_fields(self):
        first = gate.location_fingerprint(self.row)
        self.assertNotEqual(first, gate.location_fingerprint({**self.row, "name": "same name"}))
        for change in ({"latitude": float("nan")}, {"latitude": True}, {"longitude": 181}):
            with self.assertRaises(gate.CrosswalkError):
                gate.location_fingerprint({**self.row, **change})
        del self.row["ward"]
        with self.assertRaises(gate.CrosswalkError):
            gate.location_fingerprint(self.row)

    def test_inputs_are_not_mutated(self):
        before = deepcopy((self.catalog, self.source, self.crosswalk))
        self.validate()
        self.assertEqual((self.catalog, self.source, self.crosswalk), before)


class PinnedFileAndCliTests(unittest.TestCase):
    def test_hash_mismatch_duplicate_keys_and_nonfinite_json_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.json"
            for data, code in ((b"{}", "input_hash_mismatch"),
                               (b'{"id":1,"id":2}', "duplicate_json_key"),
                               (b'{"number":NaN}', "nonfinite_json_number")):
                with self.subTest(code=code):
                    path.write_bytes(data)
                    pin = "0" * 64 if code == "input_hash_mismatch" else hashlib.sha256(data).hexdigest()
                    with self.assertRaisesRegex(gate.CrosswalkError, code):
                        gate.load_pinned(path, pin)

    def test_cli_validates_pinned_files_without_overwriting_a_report(self):
        catalog, source, crosswalk, _ = fixtures()
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            command = [sys.executable, str(Path(gate.__file__).resolve())]
            for name, value in (("source", source), ("catalog", catalog), ("crosswalk", crosswalk)):
                path = directory / (name + ".json")
                path.write_bytes(encoded(value))
                command.extend(["--" + name, str(path), "--" + name + "-sha256", sha(value)])
            report = directory / "report.json"
            command.extend(["--project-ref", PROJECT, "--as-of", "2026-12-02T12:00:00Z", "--report", str(report)])
            run = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertFalse(json.loads(report.read_text())["activationAllowed"])
            original = report.read_bytes()
            rerun = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(rerun.returncode, 1)
            self.assertIn("file_unavailable_or_report_exists", rerun.stderr)
            self.assertEqual(report.read_bytes(), original)
            source_path = directory / "source.json"
            source_path.write_text("{}")
            report.unlink()
            changed = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(changed.returncode, 1)
            self.assertIn("input_hash_mismatch", changed.stderr)
            self.assertFalse(report.exists())


if __name__ == "__main__":
    unittest.main()
