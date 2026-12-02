"""Contract tests for the offline importer; no network or database is used."""

import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


SPEC = importlib.util.spec_from_file_location("mtaa_import", Path(__file__).with_name("import_mtaa_legacy.py"))
importer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(importer)

HEADER = ["REGION", "POSTCODE", "DISTRICT", "POSTCODE", "WARD", "POSTCODE", "STREET", "PLACES"]
ROW = ["ARUSHA", "23", "ARUSHA CBD", "231", "SEKEI", "23101", "SANAWARI", ""]


class MtaaImporterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="mtaa-import-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        (self.source / "locations").mkdir(parents=True)

    def fixture(self, rows, *, header=HEADER, filename="arusha.csv"):
        handle = io.StringIO(newline="")
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
        raw = handle.getvalue().encode("utf-8")
        path = "locations/" + filename
        (self.source / path).write_bytes(raw)
        manifest = {
            "schemaVersion": 1, "normalization": importer.NORMALIZATION,
            "source": {"namespace": "mtaa-test-v1", "commit": "a" * 40},
            "files": [{"path": path, "sha256": hashlib.sha256(raw).hexdigest(), "rows": len(rows)}],
            "recordSemantics": {"kind": "legacy_postal_path"},
            "coverage": {"hasCoordinates": False}, "licenses": {"reuseStatus": "unresolved"},
        }
        manifest_path = self.root / "source-manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return manifest, manifest_path

    def audit(self, rows, manifest=None):
        entries = [{"fields": row, "reference": {"path": "locations/arusha.csv", "recordNumber": i,
                    "lineStart": i + 1, "lineEnd": i + 1, "rawFields": row}}
                   for i, row in enumerate(rows, 1)]
        return importer.audit_records(entries, manifest or {"source": {"namespace": "mtaa-test-v1"}})

    def test_csv_quoted_commas_multiline_and_escaped_quotes_keep_record_boundaries(self):
        row = ROW[:]
        row[6], row[7] = 'STREET, "B"', "PLACE\nSECOND LINE"
        self.fixture([row, ROW])
        records = importer.parse_csv((self.source / "locations/arusha.csv").read_bytes(), "locations/arusha.csv")
        self.assertEqual(records[0]["fields"], row)
        self.assertEqual(records[0]["reference"]["lineStart"], 2)
        self.assertEqual(records[0]["reference"]["lineEnd"], 3)
        self.assertEqual(records[1]["reference"]["lineStart"], 4)

    def test_unrecognized_or_reordered_header_stops_import(self):
        header = HEADER[:]
        header[0], header[2] = header[2], header[0]
        self.fixture([ROW], header=header)
        with self.assertRaisesRegex(importer.ImportErrorDetail, "Unrecognized CSV header"):
            importer.parse_csv((self.source / "locations/arusha.csv").read_bytes(), "locations/arusha.csv")

    def test_unclosed_quoted_csv_stops_instead_of_silently_dropping_rows(self):
        path = self.source / "locations/arusha.csv"
        path.write_text(",".join(HEADER) + '\nARUSHA,23,ARUSHA CBD,231,SEKEI,23101,"unclosed\n', encoding="utf-8")
        with self.assertRaisesRegex(importer.ImportErrorDetail, "Invalid CSV"):
            importer.parse_csv(path.read_bytes(), "locations/arusha.csv")

    def test_duplicate_identity_preserves_all_raw_references_and_aliases(self):
        alternate = [field.lower() for field in ROW]
        alternate[6] = " sanawari  "
        staged, quarantine, audit = self.audit([ROW, alternate])
        self.assertEqual(len(staged), 1)
        self.assertEqual(quarantine, [])
        self.assertEqual(audit["duplicateRows"]["normalized"], 1)
        self.assertEqual(len(staged[0]["sourceReferences"]), 2)
        self.assertEqual(set(staged[0]["aliases"]["streetOrVillageName"]), {"SANAWARI", " sanawari  "})
        self.assertEqual(staged[0]["sourceReferences"][1]["rawFields"], alternate)

    def test_ids_survive_row_reorder_but_preserve_parent_and_code_scope(self):
        same_name_other_parent = ["ARUSHA", "23", "MERU", "233", "SEKEI", "23301", "SANAWARI", ""]
        before, _, _ = self.audit([ROW, same_name_other_parent])
        after, _, _ = self.audit([same_name_other_parent, ROW])
        self.assertEqual({r["id"] for r in before}, {r["id"] for r in after})
        self.assertEqual(len({r["id"] for r in before}), 2)
        changed_code = ROW[:]
        changed_code[5] = "23102"
        self.assertNotEqual(importer.record_id("mtaa-test-v1", ROW), importer.record_id("mtaa-test-v1", changed_code))
        self.assertNotEqual(importer.record_id("mtaa-test-v1", ROW), importer.record_id("another-source", ROW))

    def test_duplicate_representative_fields_do_not_depend_on_row_order(self):
        alternate = [field.lower() for field in ROW]
        alternate[6] = "sanawari  "
        before, _, _ = self.audit([ROW, alternate])
        after, _, _ = self.audit([alternate, ROW])
        self.assertEqual(before[0]["fields"], after[0]["fields"])
        self.assertEqual(before[0]["aliases"], after[0]["aliases"])
        for result in (before, after):
            self.assertEqual({tuple(ref["rawFields"]) for ref in result[0]["sourceReferences"]},
                             {tuple(ROW), tuple(alternate)})

    def test_postcodes_are_exact_strings_without_fuzzy_correction(self):
        malformed = ROW[:]
        malformed[5] = "231010"
        zero_prefixed = ["TEST", "01", "TEST DISTRICT", "012", "TEST WARD", "01234", "PLACE", ""]
        staged, quarantined, _ = self.audit([malformed, zero_prefixed])
        self.assertEqual(len(staged), 1)
        self.assertEqual(staged[0]["fields"]["wardPostcode"], "01234")
        self.assertEqual(quarantined[0]["fields"]["wardPostcode"], "231010")
        self.assertIn("invalid_ward_postcode", quarantined[0]["reasons"])

    def test_all_conflicting_ward_names_and_codes_are_quarantined(self):
        second = ROW[:]
        second[4], second[6] = "OTHER WARD", "OTHER STREET"
        third = ROW[:]
        third[5], third[6] = "23102", "THIRD STREET"
        staged, quarantined, audit = self.audit([ROW, second, third])
        self.assertEqual(staged, [])
        self.assertEqual(len(quarantined), 3)
        self.assertEqual(audit["conflictingRelations"]["ward"], {"nameToCodes": 1, "codeToNames": 1})
        self.assertEqual(audit["quarantinedSourceRows"], 3)

    def test_dar_postal_exception_is_explicit_and_not_applied_to_other_regions(self):
        dar = ["DAR-ES-SALAAM", "11", "KINONDONI", "14", "MBEZI", "14101", "PLACE", ""]
        other = dar[:]
        other[0] = "ARUSHA"
        manifest = {"source": {"namespace": "mtaa-test-v1"}, "postalPrefixExceptions": [{
            "regionName": "DAR-ES-SALAAM", "regionPostalPrefix": "11", "districtPostalPrefixes": ["14"]}]}
        self.assertNotIn("district_region_prefix_mismatch", importer.row_reasons(dar, manifest))
        self.assertIn("district_region_prefix_mismatch", importer.row_reasons(other, manifest))

    def test_prefix_hazard_and_missing_locality_are_never_guessed(self):
        mismatch = ROW[:]
        mismatch[5] = "73733"
        empty = ROW[:]
        empty[6] = ""
        _, quarantined, _ = self.audit([mismatch, empty])
        reasons = {reason for row in quarantined for reason in row["reasons"]}
        self.assertIn("ward_district_prefix_mismatch", reasons)
        self.assertIn("missing_locality", reasons)

    def test_known_upstream_discrepancy_follows_content_not_row_order(self):
        other = ROW[:]
        other[6] = "OTHER STREET"
        manifest = {"source": {"namespace": "mtaa-test-v1"}, "knownQuarantine": [{
            "path": "locations/arusha.csv", "recordSha256": importer.record_digest(ROW),
            "sourceLine": 2, "reason": "upstream_ward_name_discrepancy"}]}
        staged, quarantined, _ = self.audit([other, ROW], manifest)
        self.assertEqual(len(staged), 1)
        self.assertEqual(quarantined[0]["fields"]["streetOrVillageName"], "SANAWARI")
        self.assertEqual(quarantined[0]["sourceReferences"][0]["lineStart"], 3)

    def test_unmatched_pinned_discrepancy_stops_import(self):
        manifest = {"source": {"namespace": "mtaa-test-v1"}, "knownQuarantine": [{
            "path": "locations/arusha.csv", "recordSha256": "0" * 64, "reason": "source_discrepancy"}]}
        with self.assertRaisesRegex(importer.ImportErrorDetail, "does not match"):
            self.audit([ROW], manifest)

    def test_checksum_failure_creates_no_partial_output(self):
        _, manifest = self.fixture([ROW])
        with (self.source / "locations/arusha.csv").open("a") as handle:
            handle.write("tampered\n")
        output = self.root / "output"
        with self.assertRaisesRegex(importer.ImportErrorDetail, "SHA-256 mismatch"):
            importer.run_import(self.source, output, manifest, verify_git=False)
        self.assertFalse(output.exists())

    def test_file_mutation_after_checksum_cannot_change_imported_bytes(self):
        _, manifest = self.fixture([ROW])
        csv_path = self.source / "locations/arusha.csv"
        verified_bytes = csv_path.read_bytes()
        original_parser = importer.parse_csv

        def mutate_before_parsing(raw, relative_path):
            csv_path.write_bytes(verified_bytes.replace(b"SANAWARI", b"UNVERIFIED NEW VALUE"))
            return original_parser(raw, relative_path)

        output = self.root / "verified-output"
        with mock.patch.object(importer, "parse_csv", side_effect=mutate_before_parsing):
            importer.run_import(self.source, output, manifest, verify_git=False)
        self.assertIn(b"UNVERIFIED NEW VALUE", csv_path.read_bytes())
        record = json.loads((output / "staged.ndjson").read_text())
        self.assertEqual(record["fields"]["streetOrVillageName"], "SANAWARI")
        self.assertEqual(record["sourceReferences"][0]["rawFields"], ROW)
        provenance = json.loads((output / "manifest.json").read_text())
        self.assertEqual(provenance["inputs"][0]["sha256"], hashlib.sha256(verified_bytes).hexdigest())

    def test_extra_csv_and_wrong_checkout_are_rejected(self):
        manifest, _ = self.fixture([ROW])
        (self.source / "locations/unreviewed.csv").write_text(",".join(HEADER) + "\n")
        with self.assertRaisesRegex(importer.ImportErrorDetail, "CSV inventory differs"):
            importer.read_inputs(self.source, manifest, verify_git=False)
        with self.assertRaisesRegex(importer.ImportErrorDetail, "Git checkout"):
            importer.read_inputs(self.source, manifest)

    def test_output_is_reproducible_unverified_and_never_overwritten(self):
        _, manifest = self.fixture([ROW])
        outputs = [self.root / "first", self.root / "second"]
        for output in outputs:
            importer.run_import(self.source, output, manifest, verify_git=False)
        self.assertEqual({path.name for path in outputs[0].iterdir()},
                         {"staged.ndjson", "quarantine.ndjson", "manifest.json", "audit.json"})
        for path in outputs[0].iterdir():
            self.assertEqual(path.read_bytes(), (outputs[1] / path.name).read_bytes())
        provenance = json.loads((outputs[0] / "manifest.json").read_text())
        self.assertIs(provenance["publication"]["allowed"], False)
        record = json.loads((outputs[0] / "staged.ndjson").read_text())
        self.assertEqual(record["status"], "staging_unverified")
        self.assertIsNone(record["administrativeCrosswalk"])
        self.assertIsNone(record["coordinates"])
        with self.assertRaisesRegex(importer.ImportErrorDetail, "already exists"):
            importer.run_import(self.source, outputs[0], manifest, verify_git=False)

    def test_output_cannot_pollute_the_source_checkout(self):
        _, manifest = self.fixture([ROW])
        output = self.source / "generated"
        with self.assertRaisesRegex(importer.ImportErrorDetail, "outside"):
            importer.run_import(self.source, output, manifest, verify_git=False)
        self.assertFalse(output.exists())

    def test_output_created_during_finalization_is_not_replaced(self):
        _, manifest = self.fixture([ROW])
        output = self.root / "raced-output"
        original_write = Path.write_text
        original_inode = []

        def concurrent_creation(path, *args, **kwargs):
            result = original_write(path, *args, **kwargs)
            if path.name == "manifest.json" and path.parent.name.startswith(".mtaa-staging-"):
                output.mkdir()
                original_inode.append(output.stat().st_ino)
            return result

        with mock.patch.object(Path, "write_text", concurrent_creation):
            with self.assertRaises(FileExistsError):
                importer.run_import(self.source, output, manifest, verify_git=False)
        self.assertEqual(output.stat().st_ino, original_inode[0])
        self.assertEqual(list(output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
