"""Synthetic archive tests; no network, external GIS package or real dataset."""

import copy
import hashlib
import html
import io
import json
from pathlib import Path
import stat
import struct
import tempfile
import unittest
import warnings
import zipfile

import import_nbs_wards as importer


class NbsArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mtaa-nbs-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = json.loads(importer.DEFAULT_MANIFEST.read_text())
        self.stem = self.base["layerStem"]

    def row(self, **changes):
        row = {"OBJECTID_1": "1", "OBJECTID": "1", "reg_code": "01", "reg_name": "Region One",
               "dist_code": "01", "dist_name": "District One", "counc_code": "01", "counc_name": "Council One",
               "const_code": "1", "const_name": "Constituency One", "div_code": "1", "div_name": "Division One",
               "ward_code": "001", "ward_name": "Ward One", "Shape_Leng": "4.00000000000",
               "Shape_Le_1": "4.00000000000", "Shape_Area": "1.00000000000"}
        return {**row, **changes}

    def dbf(self, rows):
        schema = self.base["dbfSchema"]
        header_size = 33 + len(schema) * 32
        record_size = 1 + sum(field["length"] for field in schema)
        header = bytearray(header_size)
        header[0] = 3
        struct.pack_into("<IHH", header, 4, len(rows), header_size, record_size)
        for index, field in enumerate(schema):
            position = 32 + index * 32
            name = field["name"].encode("ascii")
            header[position:position + len(name)] = name
            header[position + 11] = ord(field["type"])
            header[position + 16] = field["length"]
            header[position + 17] = field["decimalPlaces"]
        header[-1] = 13
        output = bytes(header)
        for row in rows:
            record = b" "
            for field in schema:
                value = row[field["name"]].encode("utf-8")
                self.assertLessEqual(len(value), field["length"])
                record += value.ljust(field["length"], b" ") if field["type"] == "C" else value.rjust(field["length"], b" ")
            output += record
        return output + b"\x1a"

    @staticmethod
    def geometry(count):
        bodies = []
        bounds = (1000.0, 2000.0, 1000.0 + count * 10 - 9, 2001.0)
        for index in range(count):
            x = 1000.0 + index * 10
            points = [(x, 2000.0), (x + 1, 2000.0), (x + 1, 2001.0), (x, 2001.0), (x, 2000.0)]
            body = struct.pack("<I4d2II", 5, x, 2000.0, x + 1, 2001.0, 1, len(points), 0)
            body += b"".join(struct.pack("<2d", *point) for point in points)
            bodies.append(body)

        def header(size):
            raw = bytearray(100)
            struct.pack_into(">I", raw, 0, 9994)
            struct.pack_into(">I", raw, 24, size // 2)
            struct.pack_into("<II4d", raw, 28, 1000, 5, *bounds)
            return bytes(raw)

        shp = header(100 + sum(8 + len(body) for body in bodies))
        shx = header(100 + len(bodies) * 8)
        for index, body in enumerate(bodies):
            shx += struct.pack(">II", len(shp) // 2, len(body) // 2)
            shp += struct.pack(">II", index + 1, len(body) // 2) + body
        return shp, shx

    def fixture(self, rows=None, mutate=None, *, extra=None, duplicate=False, symlink=False):
        rows = rows or [self.row()]
        shp, shx = self.geometry(len(rows))
        metadata_wkt = importer.KNOWN_WKT[:-1] + ',AUTHORITY["EPSG",3395]]'
        embedded = '<ProjectedCoordinateSystem><WKT>' + html.escape(metadata_wkt) + '</WKT><WKID>3395</WKID></ProjectedCoordinateSystem>'
        parts = {self.stem + ".cpg": b"UTF-8", self.stem + ".prj": importer.KNOWN_WKT.encode(),
                 self.stem + ".shp.xml": ('<metadata><peXml>' + html.escape(embedded) + '</peXml></metadata>').encode(),
                 self.stem + ".dbf": self.dbf(rows), self.stem + ".shp": shp, self.stem + ".shx": shx,
                 self.stem + ".sbn": b"", self.stem + ".sbx": b""}
        if mutate:
            mutate(parts)
        manifest = copy.deepcopy(self.base)
        manifest["source"]["version"] = "synthetic-fixture-v1"
        manifest["members"] = [{"name": name, "bytes": len(content)} for name, content in sorted(parts.items())]
        groups = lambda fields: len({tuple(row[field] for field in fields) for row in rows})
        shehia = sum(row["reg_code"] in manifest["zanzibarRegionCodes"] for row in rows)
        manifest["expected"] = {"features": len(rows), "regions": groups(("reg_code",)),
            "districts": groups(("reg_code", "dist_code")), "councils": groups(("reg_code", "dist_code", "counc_code")),
            "wardKeysWithoutDivision": groups(("reg_code", "dist_code", "counc_code", "ward_code")),
            "wardKeysWithDivision": groups(("reg_code", "dist_code", "counc_code", "div_code", "ward_code")),
            "shehia": shehia, "mainlandWards": len(rows) - shehia}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in parts.items():
                if symlink and name.endswith(".sbn"):
                    info = zipfile.ZipInfo(name)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(info, content)
                else:
                    archive.writestr(name, content)
            if extra:
                archive.writestr(extra, b"unrequested")
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    archive.writestr(self.stem + ".cpg", b"UTF-8")
        raw = buffer.getvalue()
        manifest["source"]["archiveBytes"] = len(raw)
        manifest["source"]["archiveSha256"] = hashlib.sha256(raw).hexdigest()
        archive_path = self.root / "source.zip"
        archive_path.write_bytes(raw)
        manifest_path = self.root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest))
        return archive_path, manifest_path, manifest

    def run_fixture(self, **options):
        archive, manifest, _ = self.fixture(**options)
        output = self.root / "output"
        audit = importer.run_import(archive, output, manifest)
        return output, audit

    def test_valid_archive_preserves_codes_and_projected_references_without_mapping(self):
        output, audit = self.run_fixture()
        row = json.loads((output / "staged.ndjson").read_text())
        self.assertEqual(row["sourceComponents"]["reg"]["code"], "01")
        self.assertEqual(row["sourceComponents"]["ward"]["code"], "001")
        self.assertEqual(row["geometryReference"]["crs"], "EPSG:3395")
        self.assertEqual(row["geometryReference"]["unit"], "metre")
        self.assertEqual(row["sourceFeature"]["rowNumber"], 1)
        self.assertIsNone(row["existingPlaceId"])
        self.assertIsNone(row["locationUuid"])
        self.assertIs(row["activationAllowed"], False)
        self.assertNotIn("latitude", importer.canonical(row))
        self.assertNotIn("coordinates", row["geometryReference"])
        self.assertEqual(audit["existingIdentifiersAssigned"], 0)
        release = json.loads((output / "manifest.json").read_text())
        self.assertIs(release["publicationAllowed"], False)
        self.assertIs(release["geometry"]["topologicalValidityChecked"], False)
        self.assertIs(release["geometry"]["verticesCopied"], False)

    def test_division_scope_preserves_two_wards_with_the_same_narrow_code(self):
        rows = [self.row(), self.row(OBJECTID_1="2", div_code="2", div_name="Division Two", ward_name="Ward Two")]
        output, audit = self.run_fixture(rows=rows)
        staged = [json.loads(line) for line in (output / "staged.ndjson").read_text().splitlines()]
        self.assertEqual(len({row["id"] for row in staged}), 2)
        self.assertEqual(audit["wardCodeCollisionsWithoutDivision"], 1)
        self.assertEqual(audit["objectIdDistinctCounts"]["OBJECTID"], 1)
        self.assertEqual(audit["stagedFeatures"], 2)

    def test_ambiguous_parent_names_quarantine_all_affected_features(self):
        rows = [self.row(), self.row(OBJECTID_1="2", ward_code="002", reg_name="Conflicting Region")]
        output, audit = self.run_fixture(rows=rows)
        self.assertEqual(audit["stagedFeatures"], 0)
        self.assertEqual(audit["quarantinedFeatures"], 2)
        self.assertEqual(audit["ambiguousParentScopes"]["region"], 1)
        self.assertEqual(len((output / "quarantine.ndjson").read_text().splitlines()), 2)

    def test_division_names_are_scoped_to_the_full_constituency_context(self):
        rows = [self.row(), self.row(OBJECTID_1="2", const_code="2", const_name="Constituency Two",
                                     div_name="Division Two", ward_name="Ward Two")]
        output, audit = self.run_fixture(rows=rows)
        self.assertEqual(audit["stagedFeatures"], 2)
        self.assertEqual(audit["quarantinedFeatures"], 0)
        self.assertEqual(audit["ambiguousParentScopes"]["division"], 0)
        self.assertEqual(audit["divisionCodeCollisionsWithoutConstituency"], 1)
        self.assertEqual(audit["wardCodeCollisionsWithoutDivision"], 1)
        issues = json.loads((output / "scope-code-issues.json").read_text())
        self.assertEqual(issues["divisionCodeCollisionsWithoutConstituency"], [
            {"codes": ["01", "01", "01", "1"], "constituencyCodes": ["1", "2"], "sourceRows": [1, 2]}])
        staged = [json.loads(line) for line in (output / "staged.ndjson").read_text().splitlines()]
        self.assertEqual(len({row["id"] for row in staged}), 2)

    def test_conflicting_division_names_in_one_full_context_are_quarantined(self):
        rows = [self.row(), self.row(OBJECTID_1="2", ward_code="002", div_name="Conflicting Division")]
        _, audit = self.run_fixture(rows=rows)
        self.assertEqual(audit["stagedFeatures"], 0)
        self.assertEqual(audit["quarantinedFeatures"], 2)
        self.assertEqual(audit["ambiguousParentScopes"]["division"], 1)
        self.assertEqual(audit["divisionCodeCollisionsWithoutConstituency"], 0)

    def test_full_source_identity_collision_fails_instead_of_deduplicating(self):
        with self.assertRaisesRegex(importer.NbsImportError, "Duplicate full source-code"):
            self.run_fixture(rows=[self.row(), self.row(OBJECTID_1="2")])
        self.assertFalse((self.root / "output").exists())

    def test_zanzibar_source_scope_is_retained_as_statistical_shehia(self):
        output, audit = self.run_fixture(rows=[self.row(reg_code="53", reg_name="Mjini Magharibi")])
        self.assertEqual(json.loads((output / "staged.ndjson").read_text())["kind"], "statistical_shehia")
        self.assertEqual(audit["observed"]["shehia"], 1)

    def test_archive_hash_pin_cannot_be_bypassed(self):
        archive, manifest, _ = self.fixture()
        raw = bytearray(archive.read_bytes())
        raw[-1] ^= 1
        archive.write_bytes(raw)
        with self.assertRaisesRegex(importer.NbsImportError, "SHA-256 mismatch"):
            importer.run_import(archive, self.root / "output", manifest)
        self.assertFalse((self.root / "output").exists())

    def test_archive_duplicates_extra_paths_and_symlinks_fail_closed(self):
        for options in ({"duplicate": True}, {"extra": "../escape"}, {"symlink": True}):
            with self.subTest(options=options), self.assertRaises(importer.NbsImportError):
                self.run_fixture(**options)
            self.assertFalse((self.root / "output").exists())

    def test_zip_bomb_ratio_is_rejected_before_parsing(self):
        with self.assertRaisesRegex(importer.NbsImportError, "compression ratio"):
            self.run_fixture(mutate=lambda parts: parts.update({self.stem + ".sbn": b"0" * 1024 * 1024}))

    def test_unknown_projection_or_encoding_is_rejected(self):
        for suffix, content in ((".prj", b'GEOGCS["WGS84"]'), (".cpg", b"CP1252")):
            with self.subTest(suffix=suffix), self.assertRaises(importer.NbsImportError):
                self.run_fixture(mutate=lambda parts: parts.update({self.stem + suffix: content}))

    def test_metadata_dtd_or_missing_projected_authority_is_rejected(self):
        for content in (b'<!DOCTYPE metadata [<!ENTITY x "bad">]><metadata/>', b"<metadata/>"):
            with self.subTest(content=content), self.assertRaises(importer.NbsImportError):
                self.run_fixture(mutate=lambda parts: parts.update({self.stem + ".shp.xml": content}))

    def change_dbf(self, parts, position, value):
        raw = bytearray(parts[self.stem + ".dbf"])
        raw[position:position + len(value)] = value
        parts[self.stem + ".dbf"] = bytes(raw)

    def test_deleted_unknown_schema_and_truncated_dbf_are_rejected(self):
        mutations = [lambda parts: self.change_dbf(parts, 33 + 32 * len(self.base["dbfSchema"]), b"*"),
                     lambda parts: self.change_dbf(parts, 32, b"WRONG_ID"),
                     lambda parts: parts.update({self.stem + ".dbf": parts[self.stem + ".dbf"][:-2]})]
        for mutation in mutations:
            with self.subTest(mutation=mutation), self.assertRaises(importer.NbsImportError):
                self.run_fixture(mutate=mutation)

    def test_observed_hierarchy_counts_must_match_the_pinned_manifest(self):
        archive, manifest_path, manifest = self.fixture()
        manifest["expected"]["councils"] = 2
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(importer.NbsImportError, "hierarchy counts"):
            importer.run_import(archive, self.root / "output", manifest_path)

    def mutate_binary(self, parts, suffix, offset, format_string, value):
        raw = bytearray(parts[self.stem + suffix])
        struct.pack_into(format_string, raw, offset, value)
        parts[self.stem + suffix] = bytes(raw)

    def test_shape_type_index_alignment_and_part_offsets_are_checked(self):
        mutations = [(".shp", 108, "<I", 15), (".shx", 100, ">I", 51), (".shp", 152, "<I", 1)]
        for args in mutations:
            with self.subTest(args=args), self.assertRaises(importer.NbsImportError):
                self.run_fixture(mutate=lambda parts: self.mutate_binary(parts, *args))

    def test_nonfinite_points_and_unclosed_rings_are_rejected(self):
        for offset, value in ((156, float("nan")), (220, 1000.5)):
            with self.subTest(offset=offset), self.assertRaises(importer.NbsImportError):
                self.run_fixture(mutate=lambda parts: self.mutate_binary(parts, ".shp", offset, "<d", value))

    def test_outputs_are_reproducible_and_archive_version_changes_source_ids(self):
        archive, manifest_path, manifest = self.fixture()
        first, second = self.root / "first", self.root / "second"
        importer.run_import(archive, first, manifest_path)
        importer.run_import(archive, second, manifest_path)
        for path in first.iterdir():
            self.assertEqual(path.read_bytes(), (second / path.name).read_bytes())
        manifest["source"]["version"] = "synthetic-fixture-v2"
        manifest_path.write_text(json.dumps(manifest))
        third = self.root / "third"
        importer.run_import(archive, third, manifest_path)
        self.assertNotEqual(json.loads((first / "staged.ndjson").read_text())["id"],
                            json.loads((third / "staged.ndjson").read_text())["id"])

    def test_existing_output_is_never_overwritten(self):
        archive, manifest, _ = self.fixture()
        output = self.root / "existing"
        output.mkdir()
        (output / "keep.txt").write_text("original")
        with self.assertRaisesRegex(importer.NbsImportError, "already exists"):
            importer.run_import(archive, output, manifest)
        self.assertEqual((output / "keep.txt").read_text(), "original")


if __name__ == "__main__":
    unittest.main()
