"""Pinned synthetic NBS/reference comparisons; no network or production data."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

import import_nbs_wards
import reconcile_nbs_reference as review
import test_import_nbs_wards as nbs_fixture


class NbsReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="nbs-reference-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.helper = nbs_fixture.NbsArchiveTests(methodName="runTest")
        self.helper.setUp()
        self.addCleanup(self.helper.doCleanups)

    @staticmethod
    def reference():
        return {"metadata": {"country": "TZ", "version": "fixture-v0.1"},
            "regions": [{"id": "tz2022:r:one", "name": "Region One"}],
            "councils": [{"id": "tz2022:c:one/one", "name": "Council One", "regionId": "tz2022:r:one"}],
            "wards": [{"id": "tz2022:w:one/one/one", "name": "Ward One", "kind": "ward", "councilId": "tz2022:c:one/one"}]}

    def write_json(self, path, value):
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        return review.digest(path.read_bytes())

    def fixture(self, rows=None, reference=None, retire_ids=()):
        rows = rows or [self.helper.row()]
        reference = reference or self.reference()
        archive, source_manifest, source = self.helper.fixture(rows=rows)
        staging = self.root / "staging"
        audit = import_nbs_wards.run_import(archive, staging, source_manifest)
        reference_path, retirements_path = self.root / "reference.json", self.root / "retirements.json"
        reference_sha = self.write_json(reference_path, reference)
        overlay = {"schemaVersion": 1, "dataVersion": "fixture-v0.2",
            "sourceSnapshot": {"version": reference["metadata"]["version"], "sha256": reference_sha,
                "serializedSha256": review.digest(json.dumps(reference, ensure_ascii=False, separators=(",", ":")).encode())},
            "retiredPlaces": [], "evidence": {"fixture": {"url": "https://example.test/census", "sha256": "b" * 64}}}
        for row in reference["wards"]:
            if row["id"] in retire_ids:
                overlay["retiredPlaces"].append({**row, "reason": "synthetic_aggregate_record", "replacementId": None, "evidence": ["fixture"]})
        retirement_sha = self.write_json(retirements_path, overlay)
        aliases_path, pins_path = self.root / "aliases.json", self.root / "pins.json"
        aliases = {"schemaVersion": 1, "contract": "mtaa-nbs-reference-review-aliases-v1",
            "archiveSha256": source["source"]["archiveSha256"], "referenceSha256": reference_sha,
            "retirementsSha256": retirement_sha, "aliases": []}
        aliases_sha = self.write_json(aliases_path, aliases)
        pins = {"schemaVersion": 1, "contract": "mtaa-nbs-reference-inputs-v1",
            "nbs": {"manifestSha256": review.digest((staging / "manifest.json").read_bytes()),
                "archiveSha256": source["source"]["archiveSha256"], "namespace": source["source"]["namespace"],
                "version": source["source"]["version"], "features": len(rows),
                "stagedFeatures": audit["stagedFeatures"], "quarantinedFeatures": audit["quarantinedFeatures"]},
            "reference": {"sha256": reference_sha, "version": reference["metadata"]["version"],
                "counts": {key: len(reference[key]) for key in ("regions", "councils", "wards")}},
            "retirements": {"sha256": retirement_sha, "dataVersion": overlay["dataVersion"],
                "retiredPlaces": len(retire_ids), "activeFeatures": len(reference["wards"]) - len(retire_ids)},
            "aliases": {"sha256": aliases_sha}}
        self.write_json(pins_path, pins)
        source_rows = [json.loads(line) for name in ("staged.ndjson", "quarantine.ndjson")
                       for line in (staging / name).read_text().splitlines()]
        return {"staging": staging, "reference": reference_path, "retirements": retirements_path,
                "aliases": aliases_path, "pins": pins_path, "pinsValue": pins, "aliasesValue": aliases,
                "overlayValue": overlay, "referenceValue": reference, "sourceRows": source_rows}

    def run_fixture(self, fixture, name="output"):
        output = self.root / name
        audit = review.run_review(fixture["staging"], fixture["reference"], fixture["retirements"], output,
                                  fixture["pins"], fixture["aliases"])
        return output, audit

    def aliases(self, fixture, entries):
        fixture["aliasesValue"]["aliases"] = entries
        fixture["pinsValue"]["aliases"]["sha256"] = self.write_json(fixture["aliases"], fixture["aliasesValue"])
        self.write_json(fixture["pins"], fixture["pinsValue"])

    def council_alias(self, fixture):
        source = fixture["sourceRows"][0]
        target = fixture["referenceValue"]["councils"][0]
        region = fixture["referenceValue"]["regions"][0]
        return {"id": "council-translation-fixture", "level": "council", "scope": "review_candidates_only", "reviewState": "pending_review",
            "sourceCodes": [source["sourceComponents"][level]["code"] for level in review.COUNCIL_CODES],
            "sourceNames": [source["sourceComponents"]["reg"]["name"], source["sourceComponents"]["counc"]["name"]],
            "referenceId": target["id"], "referenceNames": [region["name"], target["name"]],
            "rationale": "Explicit synthetic bilingual council-type comparison; candidate only.",
            "evidence": {"sourceArchiveSha256": fixture["pinsValue"]["nbs"]["archiveSha256"],
                         "referenceSha256": fixture["pinsValue"]["reference"]["sha256"],
                         "sourceRows": [source["sourceFeature"]["rowNumber"]], "urls": ["https://example.test/census"]}}

    def ward_alias(self, fixture, target_id):
        source = fixture["sourceRows"][0]
        index, _ = review.read_reference(fixture["reference"], fixture["retirements"], fixture["pinsValue"])
        return {"id": "ward-spelling-fixture", "level": "ward", "scope": "review_candidates_only", "reviewState": "pending_review",
                "sourceFeatureId": source["id"], "sourcePath": review.source_path(source),
                "referenceId": target_id, "referencePath": review.reference_path(index["wards"][target_id], index),
                "rationale": "Explicit synthetic spelling comparison; candidate only.",
                "evidence": {"sourceArchiveSha256": fixture["pinsValue"]["nbs"]["archiveSha256"],
                             "referenceSha256": fixture["pinsValue"]["reference"]["sha256"],
                             "sourceRows": [source["sourceFeature"]["rowNumber"]], "urls": ["https://example.test/census"]}}

    def ndjson(self, output, name):
        return [json.loads(line) for line in (output / name).read_text().splitlines()]

    def test_exact_full_path_is_only_a_review_candidate_and_preserves_ids(self):
        fixture = self.fixture()
        output, audit = self.run_fixture(fixture)
        row = self.ndjson(output, "source-review.ndjson")[0]
        self.assertEqual(row["matchStatus"], "exact_parent_path_candidate")
        self.assertEqual(row["candidateReferenceIds"], ["tz2022:w:one/one/one"])
        self.assertTrue(row["crosswalkReviewEligible"])
        self.assertIsNone(row["selectedReferenceId"])
        self.assertIsNone(row["locationUuid"])
        self.assertFalse(row["activationAllowed"])
        self.assertEqual(audit["existingIdentifiersChanged"], 0)
        self.assertEqual(audit["parentAssignments"], 0)
        self.assertEqual(self.ndjson(output, "reference-review.ndjson")[0]["reference"]["id"], "tz2022:w:one/one/one")

    def test_same_region_name_under_a_different_council_is_only_a_hint(self):
        reference = self.reference()
        reference["councils"][0]["name"] = "Other Council"
        fixture = self.fixture(reference=reference)
        output, audit = self.run_fixture(fixture)
        row = self.ndjson(output, "source-review.ndjson")[0]
        self.assertEqual(row["candidateReferenceIds"], [])
        self.assertEqual(row["matchStatus"], "unmatched_council")
        self.assertEqual(row["sameNameInRegionReviewHints"][0]["id"], reference["wards"][0]["id"])
        self.assertFalse(row["hintsAreAssignments"])
        self.assertEqual(audit["unambiguousNonquarantinedReviewPairs"], 0)

    def test_same_source_name_with_distinct_division_codes_stays_ambiguous(self):
        fixture = self.fixture(rows=[self.helper.row(), self.helper.row(OBJECTID_1="2", div_code="2", div_name="Division Two")])
        output, audit = self.run_fixture(fixture)
        self.assertEqual(audit["sourceMatchStatusCounts"], {"ambiguous_source_path": 2})
        self.assertEqual(audit["referenceMatchStatusCounts"], {"multiple_source_candidates": 1})
        self.assertTrue(all(not row["crosswalkReviewEligible"] for row in self.ndjson(output, "source-review.ndjson")))

    def test_duplicate_reference_names_do_not_select_a_first_id(self):
        reference = self.reference()
        reference["wards"].append({**reference["wards"][0], "id": "tz2022:w:one/one/second-id"})
        output, audit = self.run_fixture(self.fixture(reference=reference))
        self.assertEqual(audit["sourceMatchStatusCounts"], {"ambiguous_reference_path": 1})
        self.assertEqual(len(self.ndjson(output, "source-review.ndjson")[0]["candidateReferenceIds"]), 2)

    def test_same_council_name_in_distinct_source_districts_cannot_merge_features(self):
        fixture = self.fixture(rows=[self.helper.row(), self.helper.row(OBJECTID_1="2", dist_code="02", dist_name="District Two")])
        _, audit = self.run_fixture(fixture)
        self.assertEqual(audit["sourceCouncils"], 2)
        self.assertEqual(audit["sourceMatchStatusCounts"], {"ambiguous_source_council_scope": 2})
        self.assertEqual(audit["unambiguousNonquarantinedReviewPairs"], 0)

    def test_distinct_source_council_scopes_remain_ambiguous_even_with_unique_child_names(self):
        reference = self.reference()
        reference["wards"].append({**reference["wards"][0], "id": "tz2022:w:one/one/two", "name": "Ward Two"})
        rows = [self.helper.row(), self.helper.row(OBJECTID_1="2", dist_code="02", dist_name="District Two", ward_name="Ward Two")]
        _, audit = self.run_fixture(self.fixture(rows=rows, reference=reference))
        self.assertEqual(audit["sourceMatchStatusCounts"], {"ambiguous_source_council_scope": 2})
        self.assertEqual(audit["unambiguousReviewCouncilPairs"], 0)
        self.assertEqual(audit["unambiguousNonquarantinedReviewPairs"], 0)

    def test_quarantined_source_features_remain_visible_and_ineligible(self):
        rows = [self.helper.row(), self.helper.row(OBJECTID_1="2", ward_code="002", ward_name="Ward Two", div_name="Conflicting Division")]
        reference = self.reference()
        reference["wards"].append({**reference["wards"][0], "id": "tz2022:w:one/one/two", "name": "Ward Two"})
        output, audit = self.run_fixture(self.fixture(rows=rows, reference=reference))
        self.assertEqual(audit["sourceQuarantinedFeatures"], 2)
        self.assertEqual(audit["unambiguousNonquarantinedReviewPairs"], 0)
        self.assertEqual(audit["referenceMatchStatusCounts"], {"source_quarantined": 2})
        self.assertTrue(all(row["sourceQuarantineReasons"] for row in self.ndjson(output, "source-review.ndjson")))

    def test_retired_id_is_reported_and_never_reactivated_or_replaced(self):
        identity = self.reference()["wards"][0]["id"]
        output, audit = self.run_fixture(self.fixture(retire_ids=[identity]))
        source = self.ndjson(output, "source-review.ndjson")[0]
        self.assertEqual(source["matchStatus"], "retired_reference_only")
        self.assertEqual(source["candidateReferenceIds"], [])
        self.assertEqual(source["retiredReferenceIds"], [identity])
        retired = self.ndjson(output, "retired-reference.ndjson")[0]
        self.assertFalse(retired["selectable"])
        self.assertIsNone(retired["replacementId"])
        self.assertEqual(audit["rawReferenceFeatures"], 1)
        self.assertEqual(audit["activeReferenceFeatures"], 0)

    def test_invalid_retirement_bindings_fail_before_output(self):
        identity = self.reference()["wards"][0]["id"]
        fixture = self.fixture(retire_ids=[identity])
        original = copy.deepcopy(fixture["overlayValue"])
        mutations = [lambda overlay: overlay["sourceSnapshot"].update(sha256="d" * 64),
                     lambda overlay: overlay["retiredPlaces"][0].update(replacementId="tz2022:c:one/one"),
                     lambda overlay: overlay["retiredPlaces"][0].update(name="Different Name"),
                     lambda overlay: overlay["retiredPlaces"][0].update(evidence=[])]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                value = copy.deepcopy(original)
                mutate(value)
                fixture["pinsValue"]["retirements"]["sha256"] = self.write_json(fixture["retirements"], value)
                self.write_json(fixture["pins"], fixture["pinsValue"])
                with self.assertRaises(review.ReconciliationError):
                    self.run_fixture(fixture)
                self.assertFalse((self.root / "output").exists())

    def test_literal_council_alias_requires_evidence_and_remains_pending(self):
        reference = self.reference()
        reference["councils"][0]["name"] = "One District Council"
        fixture = self.fixture(rows=[self.helper.row(counc_name="Halmashauri ya Wilaya ya One")], reference=reference)
        self.aliases(fixture, [self.council_alias(fixture)])
        output, audit = self.run_fixture(fixture)
        row = self.ndjson(output, "source-review.ndjson")[0]
        self.assertEqual(row["matchStatus"], "explicit_alias_path_candidate")
        self.assertEqual(row["aliasEvidenceIds"], ["council-translation-fixture"])
        self.assertEqual(row["reviewState"], "pending_review")
        self.assertEqual(audit["unambiguousNonquarantinedReviewPairs"], 1)

    def test_alias_without_evidence_or_exact_source_literals_is_rejected(self):
        fixture = self.fixture(rows=[self.helper.row(counc_name="Halmashauri ya Wilaya ya One")])
        for change in ({"evidence": {}}, {"sourceNames": ["Region One", "Unobserved Council"]}):
            with self.subTest(change=change):
                self.aliases(fixture, [{**self.council_alias(fixture), **change}])
                with self.assertRaises(review.ReconciliationError):
                    self.run_fixture(fixture)
                self.assertFalse((self.root / "output").exists())

    def test_alias_cannot_override_an_exact_council_match(self):
        fixture = self.fixture()
        self.aliases(fixture, [self.council_alias(fixture)])
        with self.assertRaisesRegex(review.ReconciliationError, "override an exact"):
            self.run_fixture(fixture)

    def test_literal_ward_alias_with_evidence_preserves_the_exact_parent(self):
        fixture = self.fixture(rows=[self.helper.row(ward_name="Ward-One")])
        self.aliases(fixture, [self.ward_alias(fixture, "tz2022:w:one/one/one")])
        output, audit = self.run_fixture(fixture)
        row = self.ndjson(output, "source-review.ndjson")[0]
        self.assertEqual(row["matchStatus"], "explicit_alias_path_candidate")
        self.assertEqual(row["aliasEvidenceIds"], ["ward-spelling-fixture"])
        self.assertEqual(audit["unambiguousNonquarantinedReviewPairs"], 1)
        self.assertIsNone(row["selectedReferenceId"])

    def test_ward_alias_cannot_cross_a_parent_or_target_a_retired_id(self):
        reference = self.reference()
        reference["councils"].append({"id": "tz2022:c:one/two", "name": "Council Two", "regionId": "tz2022:r:one"})
        reference["wards"].append({"id": "tz2022:w:one/two/two", "name": "Ward Two", "kind": "ward", "councilId": "tz2022:c:one/two"})
        fixture = self.fixture(rows=[self.helper.row(ward_name="Variant")], reference=reference,
                               retire_ids=["tz2022:w:one/one/one"])
        self.aliases(fixture, [self.ward_alias(fixture, "tz2022:w:one/two/two")])
        with self.assertRaisesRegex(review.ReconciliationError, "cross a parent"):
            self.run_fixture(fixture)
        self.aliases(fixture, [self.ward_alias(fixture, "tz2022:w:one/one/one")])
        with self.assertRaisesRegex(review.ReconciliationError, "retired"):
            self.run_fixture(fixture)

    def test_punctuation_is_not_removed_to_manufacture_a_name_match(self):
        reference = self.reference()
        reference["wards"][0]["name"] = "Ward-One"
        output, audit = self.run_fixture(self.fixture(reference=reference))
        self.assertEqual(audit["candidateEdges"], 0)
        self.assertEqual(self.ndjson(output, "source-review.ndjson")[0]["sameNameInRegionReviewHints"], [])

    def test_staging_manifest_pin_rejects_tampered_payload_and_recomputed_hashes(self):
        fixture = self.fixture()
        staged_path = fixture["staging"] / "staged.ndjson"
        row = json.loads(staged_path.read_text())
        row["sourceAttributes"]["ward_name"] = "Forged Ward"
        staged_path.write_text(review.canonical(row) + "\n")
        release_path = fixture["staging"] / "manifest.json"
        release = json.loads(release_path.read_text())
        release["outputSha256"]["staged.ndjson"] = review.digest(staged_path.read_bytes())
        release_path.write_text(review.canonical(release) + "\n")
        with self.assertRaisesRegex(review.ReconciliationError, "SHA-256 mismatch: manifest.json"):
            self.run_fixture(fixture)
        self.assertFalse((self.root / "output").exists())

    def test_every_input_checksum_is_checked_before_its_contents_are_used(self):
        fixture = self.fixture()
        paths = [fixture["staging"] / "quarantine.ndjson", fixture["reference"], fixture["retirements"], fixture["aliases"]]
        for path in paths:
            original = path.read_bytes()
            with self.subTest(path=path.name):
                path.write_bytes(original + b" ")
                with self.assertRaisesRegex(review.ReconciliationError, "SHA-256 mismatch"):
                    self.run_fixture(fixture)
                self.assertFalse((self.root / "output").exists())
                path.write_bytes(original)

    def test_duplicate_json_keys_and_nonfinite_values_fail_closed(self):
        for raw in (b'{"id":1,"id":2}', b'{"value":NaN}', b'{"value":Infinity}'):
            with self.subTest(raw=raw), self.assertRaises(review.ReconciliationError):
                review.parse_json(raw)

    def test_counts_are_bound_to_the_independent_input_manifest(self):
        fixture = self.fixture()
        fixture["pinsValue"]["nbs"]["features"] = 2
        self.write_json(fixture["pins"], fixture["pinsValue"])
        with self.assertRaisesRegex(review.ReconciliationError, "count mismatch"):
            self.run_fixture(fixture)

    def test_comparison_is_stable_under_record_and_reference_order(self):
        reference = self.reference()
        reference["wards"].append({**reference["wards"][0], "id": "tz2022:w:one/one/two", "name": "Ward Two"})
        fixture = self.fixture(rows=[self.helper.row(), self.helper.row(OBJECTID_1="2", ward_code="002", ward_name="Ward Two")], reference=reference)
        records, _, _ = review.read_staging(fixture["staging"], fixture["pinsValue"]["nbs"])
        index, _ = review.read_reference(fixture["reference"], fixture["retirements"], fixture["pinsValue"])
        aliases, _ = review.read_aliases(fixture["aliases"], fixture["pinsValue"], records, index)
        first, _ = review.compare(records, index, aliases)
        reordered = {key: dict(reversed(list(value.items()))) for key, value in index.items()}
        second, _ = review.compare(list(reversed(records)), reordered, aliases)
        self.assertEqual(review.canonical(first), review.canonical(second))

    def test_identical_pins_produce_identical_output_files(self):
        fixture = self.fixture()
        first, _ = self.run_fixture(fixture, "first")
        second, _ = self.run_fixture(fixture, "second")
        self.assertEqual(sorted(path.name for path in first.iterdir()), sorted(path.name for path in second.iterdir()))
        for path in first.iterdir():
            self.assertEqual(path.read_bytes(), (second / path.name).read_bytes(), path.name)

    def test_existing_output_is_not_overwritten(self):
        fixture = self.fixture()
        output = self.root / "output"
        output.mkdir()
        (output / "keep.txt").write_text("retain")
        with self.assertRaisesRegex(review.ReconciliationError, "already exists"):
            self.run_fixture(fixture)
        self.assertEqual((output / "keep.txt").read_text(), "retain")


if __name__ == "__main__":
    unittest.main()
