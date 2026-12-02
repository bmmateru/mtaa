"""Behavioral tests for review-only administrative name reconciliation."""

import csv
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from import_mtaa_legacy import FIELDS, ImportErrorDetail, NORMALIZATION, canonical_json, record_id, run_import
from reconcile_mtaa_reference import candidates_for_review, read_reference, run_reconciliation


class ReferenceReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mtaa-reference-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        (self.source / "locations").mkdir(parents=True)
        content = io.StringIO(newline="")
        writer = csv.writer(content)
        writer.writerow(["REGION", "POSTCODE", "DISTRICT", "POSTCODE", "WARD", "POSTCODE", "STREET", "PLACES"])
        writer.writerow(["ARUSHA", "23", "ARUSHA CBD", "231", "SEKEI", "23101", "SANAWARI", ""])
        raw = content.getvalue().encode()
        (self.source / "locations/arusha.csv").write_bytes(raw)
        self.manifest = self.root / "source-manifest.json"
        self.manifest.write_text(json.dumps({
            "schemaVersion": 1, "normalization": NORMALIZATION,
            "source": {"namespace": "mtaa-test-v1", "commit": "a" * 40},
            "files": [{"path": "locations/arusha.csv", "sha256": hashlib.sha256(raw).hexdigest(), "rows": 1}],
            "recordSemantics": {}, "coverage": {"hasCoordinates": False},
            "licenses": {"authoritativeReuse": "unresolved"},
        }))
        self.staging = self.root / "staging"
        run_import(self.source, self.staging, self.manifest, verify_git=False)
        self.staging_pin = hashlib.sha256((self.staging / "manifest.json").read_bytes()).hexdigest()
        self.reference = {
            "metadata": {"country": "TZ", "version": "fixture-1", "officialCodes": False},
            "regions": [{"id": "r:arusha", "name": "Arusha"}],
            "councils": [{"id": "c:a", "name": "A MUNICIPAL COUNCIL", "regionId": "r:arusha"}],
            "wards": [{"id": "tz2022:w:preserve-this-id", "name": "Sekei", "kind": "ward", "councilId": "c:a"}],
        }
        self.reference_path = self.root / "reference.json"

    def write_reference(self):
        raw = json.dumps(self.reference).encode()
        self.reference_path.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    def reconcile(self, *, exclusions=None, aliases=None, suffix="review"):
        checksum = self.write_reference()
        output = self.root / suffix
        audit = run_reconciliation(self.staging, self.reference_path, checksum, output,
                                   self.manifest, exclusions, staging_manifest_sha256=self.staging_pin,
                                   region_aliases_path=aliases)
        rows = [json.loads(line) for line in (output / "review-candidates.ndjson").read_text().splitlines()]
        return rows, audit, json.loads((output / "manifest.json").read_text())

    def test_single_name_match_preserves_reference_id_without_assignment(self):
        rows, audit, release = self.reconcile()
        self.assertEqual(rows[0]["candidateStatus"], "single_name_candidate")
        self.assertEqual(rows[0]["candidates"][0]["id"], "tz2022:w:preserve-this-id")
        self.assertEqual(rows[0]["legacyFields"]["postalDistrictName"], "ARUSHA CBD")
        self.assertEqual(rows[0]["candidates"][0]["councilName"], "A MUNICIPAL COUNCIL")
        self.assertEqual(rows[0]["reviewState"], "pending_review")
        self.assertIsNone(rows[0]["selectedReferenceId"])
        self.assertIsNone(rows[0]["administrativeCrosswalk"])
        self.assertIs(rows[0]["activationAllowed"], False)
        self.assertIs(rows[0]["councilInferenceUsed"], False)
        self.assertEqual(audit["approvedAssignments"], 0)
        self.assertIs(release["publicationAllowed"], False)
        self.assertIs(release["activationAllowed"], False)
        self.assertIs(release["inputs"]["reference"]["metadata"]["officialCodes"], False)

    def test_same_name_in_multiple_councils_retains_all_candidates(self):
        self.reference["councils"].append({"id": "c:b", "name": "ARUSHA CBD", "regionId": "r:arusha"})
        self.reference["wards"].append({"id": "w:b", "name": "SEKEI", "kind": "ward", "councilId": "c:b"})
        rows, _, _ = self.reconcile()
        self.assertEqual(rows[0]["candidateStatus"], "ambiguous_ward")
        self.assertEqual(len(rows[0]["candidates"]), 2)
        self.assertIsNone(rows[0]["selectedReferenceId"])

    def test_same_ward_name_in_another_region_is_not_a_candidate(self):
        self.reference["regions"].append({"id": "r:other", "name": "Other Region"})
        self.reference["councils"].append({"id": "c:other", "name": "Other Council", "regionId": "r:other"})
        self.reference["wards"].append({"id": "w:other", "name": "Sekei", "kind": "ward", "councilId": "c:other"})
        rows, _, _ = self.reconcile()
        self.assertEqual([row["id"] for row in rows[0]["candidates"]], ["tz2022:w:preserve-this-id"])

    def test_spelling_and_postcode_similarity_do_not_produce_a_match(self):
        self.reference["wards"][0].update({"name": "Sekie", "postcode": "23101"})
        rows, _, _ = self.reconcile()
        self.assertEqual(rows[0]["candidateStatus"], "unmatched_ward")
        self.assertEqual(rows[0]["candidates"], [])
        self.assertIs(rows[0]["postcodeMatchUsed"], False)

    def test_region_name_is_not_fuzzily_repaired(self):
        self.reference["regions"][0]["name"] = "Arusha Region"
        rows, audit, _ = self.reconcile()
        self.assertEqual(rows[0]["candidateStatus"], "unmatched_region")
        self.assertEqual(audit["legacyRegionNamesWithoutExactReferenceName"], ["ARUSHA"])

    def alias_fixture(self):
        checksum = self.write_reference()
        alias = {
            "schemaVersion": 1, "kind": "mtaa-region-name-review-aliases",
            "sourceManifestCanonicalSha256": hashlib.sha256(canonical_json(json.loads(self.manifest.read_text())).encode()).hexdigest(),
            "referenceSha256": checksum,
            "aliases": [{"id": "fixture-region-alias", "sourceRegionName": "ARUSHA", "sourceRegionPostalPrefix": "23",
                         "referenceRegionId": "r:arusha", "referenceRegionName": self.reference["regions"][0]["name"],
                         "scope": "review_candidates_only", "evidenceUrls": ["https://example.org/fixture-evidence"]}],
        }
        path = self.root / "region-aliases.json"
        path.write_text(json.dumps(alias))
        return path, alias

    def test_explicit_pinned_region_alias_does_not_approve_a_ward_assignment(self):
        self.reference["regions"][0]["name"] = "Arusha Region"
        alias_path, _ = self.alias_fixture()
        rows, audit, release = self.reconcile(aliases=alias_path)
        self.assertEqual(rows[0]["candidateStatus"], "single_name_candidate")
        self.assertEqual(rows[0]["regionMatch"], "explicit_review_alias")
        self.assertEqual(rows[0]["reviewRegionAliasId"], "fixture-region-alias")
        self.assertEqual(audit["explicitRegionAliasScopes"], 1)
        self.assertIsNone(rows[0]["selectedReferenceId"])
        self.assertIs(release["activationAllowed"], False)

    def test_region_alias_rejects_wrong_source_or_reference_pins(self):
        self.reference["regions"][0]["name"] = "Arusha Region"
        alias_path, original = self.alias_fixture()
        for field in ("sourceManifestCanonicalSha256", "referenceSha256"):
            changed = dict(original)
            changed[field] = "0" * 64
            alias_path.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ImportErrorDetail, "does not match"):
                self.reconcile(aliases=alias_path)

    def test_region_alias_cannot_override_an_exact_region_match(self):
        alias_path, _ = self.alias_fixture()
        with self.assertRaisesRegex(ImportErrorDetail, "overrides"):
            self.reconcile(aliases=alias_path)

    def test_duplicate_region_names_remain_explicitly_ambiguous(self):
        self.reference["regions"].append({"id": "r:duplicate", "name": "ARUSHA"})
        rows, _, _ = self.reconcile()
        self.assertEqual(rows[0]["candidateStatus"], "ambiguous_region")
        self.assertIsNone(rows[0]["selectedReferenceId"])

    def test_pinned_reference_exclusions_remove_candidates_without_deleting_ids(self):
        checksum = self.write_reference()
        exclusions = self.root / "exclusions.json"
        exclusions.write_text(json.dumps({"referenceSha256": checksum, "exclusions": [{
            "referenceId": "tz2022:w:preserve-this-id", "reason": "Fixture aggregate row",
            "evidenceUrls": ["https://example.org/fixture-evidence"],
        }]}))
        rows, audit, release = self.reconcile(exclusions=exclusions)
        self.assertEqual(rows[0]["candidates"], [])
        self.assertEqual(audit["referenceWardsExcluded"], 1)
        self.assertEqual(release["inputs"]["reference"]["counts"]["wardsOrShehia"], 1)
        self.assertEqual(len(json.loads(self.reference_path.read_text())["wards"]), 1)

    def test_exclusion_snapshot_mismatch_or_unknown_id_fails(self):
        checksum = self.write_reference()
        exclusions = self.root / "exclusions.json"
        exclusions.write_text(json.dumps({"referenceSha256": "0" * 64, "exclusions": []}))
        with self.assertRaisesRegex(ImportErrorDetail, "do not match"):
            read_reference(self.reference_path, checksum, exclusions)
        exclusions.write_text(json.dumps({"referenceSha256": checksum, "exclusions": [{"referenceId": "unknown"}]}))
        with self.assertRaisesRegex(ImportErrorDetail, "unknown"):
            read_reference(self.reference_path, checksum, exclusions)

    def test_duplicate_reference_ids_and_unknown_parents_fail(self):
        self.reference["wards"].append(dict(self.reference["wards"][0]))
        with self.assertRaisesRegex(ImportErrorDetail, "Duplicate reference ID"):
            read_reference(self.reference_path, self.write_reference())
        self.reference["wards"].pop()
        self.reference["wards"][0]["councilId"] = "missing"
        with self.assertRaisesRegex(ImportErrorDetail, "invalid kind or parent"):
            read_reference(self.reference_path, self.write_reference())

    def test_changed_reference_or_staging_bytes_fail_before_output(self):
        checksum = self.write_reference()
        self.reference_path.write_text("{}")
        with self.assertRaisesRegex(ImportErrorDetail, "SHA-256 mismatch"):
            run_reconciliation(self.staging, self.reference_path, checksum, self.root / "bad", self.manifest,
                               staging_manifest_sha256=self.staging_pin)
        self.assertFalse((self.root / "bad").exists())
        checksum = self.write_reference()
        with (self.staging / "staged.ndjson").open("a") as handle:
            handle.write("{}\n")
        with self.assertRaisesRegex(ImportErrorDetail, "SHA-256 mismatch"):
            run_reconciliation(self.staging, self.reference_path, checksum, self.root / "bad", self.manifest,
                               staging_manifest_sha256=self.staging_pin)
        self.assertFalse((self.root / "bad").exists())

    def test_payload_and_self_reported_manifest_hashes_cannot_replace_the_independent_release_pin(self):
        checksum = self.write_reference()
        staged_file = self.staging / "staged.ndjson"
        changed = json.loads(staged_file.read_text())
        changed["fields"]["wardName"] = "REPLACED WARD"
        changed["id"] = record_id("mtaa-test-v1", [changed["fields"][field] for field in FIELDS])
        staged_file.write_text(json.dumps(changed) + "\n")
        manifest_path = self.staging / "manifest.json"
        forged_manifest = json.loads(manifest_path.read_text())
        forged_manifest["outputSha256"]["staged.ndjson"] = hashlib.sha256(staged_file.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(forged_manifest))
        with self.assertRaisesRegex(ImportErrorDetail, "SHA-256 mismatch: manifest.json"):
            run_reconciliation(self.staging, self.reference_path, checksum, self.root / "forged-output", self.manifest,
                               staging_manifest_sha256=self.staging_pin)
        self.assertFalse((self.root / "forged-output").exists())

    def test_non_object_reference_is_rejected_cleanly(self):
        self.reference_path.write_text("[]")
        checksum = hashlib.sha256(self.reference_path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ImportErrorDetail, "must be an object"):
            read_reference(self.reference_path, checksum)

    def test_reordered_source_records_keep_candidates_and_ward_ids(self):
        checksum = self.write_reference()
        reference, _ = read_reference(self.reference_path, checksum)
        row = json.loads((self.staging / "staged.ndjson").read_text())
        other = json.loads(json.dumps(row))
        other["id"] += ":second"
        other["fields"]["wardName"] = "sekei"
        before = candidates_for_review([row, other], reference, "mtaa-test-v1")
        after = candidates_for_review([other, row], reference, "mtaa-test-v1")
        self.assertEqual(before, after)

    def test_complete_outputs_are_reproducible_and_existing_outputs_are_preserved(self):
        self.reconcile(suffix="first")
        self.reconcile(suffix="second")
        for path in (self.root / "first").iterdir():
            self.assertEqual(path.read_bytes(), (self.root / "second" / path.name).read_bytes())
        with self.assertRaisesRegex(ImportErrorDetail, "already exists"):
            self.reconcile(suffix="first")


if __name__ == "__main__":
    unittest.main()
