#!/usr/bin/env python3
"""Stage a pinned NBS statistical ward archive offline, without canonical mapping."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "data/tanzania/nbs-2022-ward-source-manifest.json"
MAX_ARCHIVE = 80 * 1024 * 1024
MAX_EXPANDED = 300 * 1024 * 1024
MAX_MEMBER = 200 * 1024 * 1024
MAX_FEATURES = 100_000
MAX_POINTS = 15_000_000
SHA256 = re.compile(r"[0-9a-f]{64}")
LEVELS = ("reg", "dist", "counc", "const", "div", "ward")
CODE_FIELDS = tuple(level + "_code" for level in LEVELS)
KNOWN_WKT = 'PROJCS["WGS_1984_World_Mercator",GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],PROJECTION["Mercator"],PARAMETER["False_Easting",0.0],PARAMETER["False_Northing",0.0],PARAMETER["Central_Meridian",0.0],PARAMETER["Standard_Parallel_1",0.0],UNIT["Meter",1.0]]'


class NbsImportError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise NbsImportError(message)


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def load_manifest(path: Path) -> dict:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(manifest, dict) and manifest.get("schemaVersion") == 1
            and manifest.get("contract") == "mtaa-nbs-ward-source-v1", "Unsupported NBS source manifest")
    source = manifest.get("source", {})
    require(isinstance(source.get("archiveSha256"), str) and bool(SHA256.fullmatch(source["archiveSha256"])), "Invalid archive checksum pin")
    require(type(source.get("archiveBytes")) is int and 0 < source["archiveBytes"] <= MAX_ARCHIVE, "Invalid archive byte limit")
    require(source.get("namespace") == "nbs-2022-ward-shapefiles" and isinstance(source.get("version"), str)
            and bool(source["version"]), "Invalid source namespace/version")
    members = manifest.get("members", [])
    require(isinstance(members, list) and len(members) == 8, "Expected eight pinned archive members")
    require(len({item["name"] for item in members}) == len(members), "Duplicate source inventory entry")
    stem = manifest.get("layerStem")
    require(isinstance(stem, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]+", stem)), "Invalid layer stem")
    require({item["name"] for item in members} == {stem + extension for extension in
            (".cpg", ".dbf", ".prj", ".sbn", ".sbx", ".shp", ".shp.xml", ".shx")}, "Unexpected source inventory")
    for item in members:
        require(type(item["bytes"]) is int and 0 <= item["bytes"] <= MAX_MEMBER, "Invalid member byte limit")
    require(0 < manifest["expected"]["features"] <= MAX_FEATURES, "Invalid expected feature count")
    require(manifest["geometry"] == {"shapeType": 5, "epsg": 3395, "unit": "metre", "wkt": KNOWN_WKT}, "Unsupported source projection/shape contract")
    return manifest


def read_archive(path: Path, manifest: dict) -> tuple[dict[str, bytes], list[dict]]:
    # Keep and parse the same bytes that passed the independent source pin.
    with path.open("rb") as handle:
        raw = handle.read(MAX_ARCHIVE + 1)
    source = manifest["source"]
    require(len(raw) <= MAX_ARCHIVE and len(raw) == source["archiveBytes"], "Archive byte length mismatch")
    require(digest(raw) == source["archiveSha256"], "Archive SHA-256 mismatch")
    expected = {item["name"]: item for item in manifest["members"]}
    result, provenance = {}, []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        require(len(entries) == len(expected), "Archive member count mismatch")
        names = [item.filename for item in entries]
        require(len(set(names)) == len(names) and set(names) == set(expected), "Unexpected or duplicate archive members")
        require(sum(item.file_size for item in entries) <= MAX_EXPANDED, "Expanded archive exceeds limit")
        for item in sorted(entries, key=lambda entry: entry.filename):
            name = item.filename
            candidate = PurePosixPath(name.replace("\\", "/"))
            require(item.orig_filename == name and not candidate.is_absolute() and ".." not in candidate.parts
                    and len(candidate.parts) == 1 and "\\" not in name and not item.is_dir(), "Unsafe archive member path")
            mode = (item.external_attr >> 16) & 0xFFFF
            require(not stat.S_ISLNK(mode), "Archive symlinks are unsupported")
            require(not (item.flag_bits & 1), "Encrypted archive members are unsupported")
            require(item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "Unsupported compression method")
            require(item.file_size == expected[name]["bytes"] and item.file_size <= MAX_MEMBER, "Archive member byte length mismatch")
            require(item.file_size <= max(1, item.compress_size) * 250, "Archive compression ratio exceeds limit")
            with archive.open(item) as member:
                content = member.read(min(MAX_MEMBER, item.file_size) + 1)
            require(len(content) == item.file_size, "Truncated or overlong archive member")
            result[name] = content
            provenance.append({"name": name, "bytes": len(content), "sha256": digest(content)})
    return result, provenance


def verify_projection(parts: dict[str, bytes], manifest: dict) -> None:
    stem = manifest["layerStem"]
    require(parts[stem + ".cpg"].decode("ascii").strip() == "UTF-8", "Unsupported DBF encoding")
    require(parts[stem + ".prj"].decode("ascii").strip() == KNOWN_WKT, "Unexpected projected coordinate reference system")
    xml = parts[stem + ".shp.xml"]
    require(len(xml) <= 1024 * 1024 and b"<!DOCTYPE" not in xml.upper() and b"<!ENTITY" not in xml.upper(), "Unsafe or oversized geometry metadata")
    root = ET.fromstring(xml)
    candidates = [node for node in root.iter() if node.tag.split("}")[-1] == "ProjectedCoordinateSystem"]
    for value in root.itertext():
        if value.strip().startswith("<ProjectedCoordinateSystem"):
            candidates.append(ET.fromstring(value.strip()))
    require(bool(candidates), "Missing projected CRS authority evidence")
    for node in candidates:
        fields = {child.tag.split("}")[-1]: child.text for child in node}
        require(fields.get("WKID") == "3395" and 'AUTHORITY["EPSG",3395]' in (fields.get("WKT") or ""), "Unexpected projected CRS authority")


def parse_dbf(raw: bytes, manifest: dict) -> list[dict]:
    require(len(raw) >= 33 and raw[0] == 3, "Unsupported or truncated DBF header")
    count = struct.unpack_from("<I", raw, 4)[0]
    header_size, record_size = struct.unpack_from("<HH", raw, 8)
    require(count == manifest["expected"]["features"] and count <= MAX_FEATURES, "DBF feature count mismatch")
    require(33 <= header_size <= len(raw) and (header_size - 33) % 32 == 0, "Invalid DBF header length")
    require(raw[header_size - 1] == 13, "Missing DBF field terminator")
    schema, offsets = [], []
    offset = 1
    for position in range(32, header_size - 1, 32):
        field = raw[position:position + 32]
        name = field[:11].split(b"\0", 1)[0].decode("ascii")
        spec = {"name": name, "type": chr(field[11]), "length": field[16], "decimalPlaces": field[17]}
        schema.append(spec)
        offsets.append(offset)
        offset += spec["length"]
    require(schema == manifest["dbfSchema"] and len({field["name"] for field in schema}) == len(schema), "Unexpected DBF schema")
    require(record_size == offset and record_size > 1, "Invalid DBF record length")
    end = header_size + count * record_size
    require(end <= len(raw) and raw[end:] in (b"", b"\x1a"), "Truncated DBF records or unexpected trailing bytes")
    rows = []
    for index in range(count):
        position = header_size + index * record_size
        record = raw[position:position + record_size]
        require(record[:1] == b" ", "Deleted or invalid DBF record marker")
        values = {}
        for spec, start in zip(schema, offsets):
            value = record[start:start + spec["length"]].decode("utf-8")
            require("\x00" not in value, "NUL in source attribute")
            values[spec["name"]] = value.rstrip(" ") if spec["type"] == "C" else value.strip(" ")
        for key, width in manifest["codeWidths"].items():
            require(bool(re.fullmatch(r"[0-9]{" + str(width) + "}", values[key])), "Malformed source code component")
        rows.append({"attributes": values, "rowNumber": index + 1,
                     "byteOffset": position, "recordSha256": digest(record)})
    return rows


def valid_bounds(bounds: tuple) -> bool:
    return len(bounds) == 4 and all(math.isfinite(value) for value in bounds) and bounds[0] <= bounds[2] and bounds[1] <= bounds[3]


def shape_header(raw: bytes) -> tuple:
    require(len(raw) >= 100, "Truncated geometry header")
    require(struct.unpack_from(">I", raw, 0)[0] == 9994 and raw[4:24] == bytes(20), "Invalid geometry file header")
    require(struct.unpack_from(">I", raw, 24)[0] * 2 == len(raw), "Geometry byte length mismatch")
    require(struct.unpack_from("<II", raw, 28) == (1000, 5), "Unsupported geometry version/type")
    bounds = struct.unpack_from("<4d", raw, 36)
    require(valid_bounds(bounds), "Invalid projected geometry bounds")
    return bounds


def parse_geometry(shp: bytes, shx: bytes, expected_count: int) -> tuple[list[dict], tuple]:
    bounds = shape_header(shp)
    require(shape_header(shx) == bounds, "SHP/SHX projected bounds differ")
    require(len(shx) == 100 + 8 * expected_count, "SHX feature count mismatch")
    records, position, total_points = [], 100, 0
    for index in range(expected_count):
        require(position + 8 <= len(shp), "Truncated SHP record header")
        number, words = struct.unpack_from(">II", shp, position)
        content_size = words * 2
        require(number == index + 1, "Nonsequential geometry record numbers")
        require(struct.unpack_from(">II", shx, 100 + index * 8) == (position // 2, words), "SHP/SHX record alignment mismatch")
        require(content_size >= 44 and position + 8 + content_size <= len(shp), "Invalid polygon record length")
        content = memoryview(shp)[position + 8:position + 8 + content_size]
        require(struct.unpack_from("<I", content, 0)[0] == 5, "Unsupported or null polygon record")
        record_bounds = struct.unpack_from("<4d", content, 4)
        require(valid_bounds(record_bounds), "Invalid polygon projected bounds")
        for axis in (0, 1):
            require(record_bounds[axis] >= bounds[axis] - 1e-7 and record_bounds[axis + 2] <= bounds[axis + 2] + 1e-7,
                    "Polygon bounds escape the geometry header")
        part_count, point_count = struct.unpack_from("<II", content, 36)
        require(0 < part_count <= point_count // 4 and point_count <= MAX_POINTS, "Invalid polygon part/point counts")
        require(content_size == 44 + 4 * part_count + 16 * point_count, "Polygon byte size does not match its arrays")
        total_points += point_count
        require(total_points <= MAX_POINTS, "Geometry point count exceeds limit")
        starts = struct.unpack_from("<" + "I" * part_count, content, 44)
        require(starts[0] == 0 and all(a < b for a, b in zip(starts, starts[1:])), "Invalid polygon part offsets")
        ends = (*starts[1:], point_count)
        require(all(end - start >= 4 for start, end in zip(starts, ends)), "Polygon ring has fewer than four points")
        point_base = 44 + 4 * part_count
        for point_index in range(point_count):
            x, y = struct.unpack_from("<2d", content, point_base + point_index * 16)
            require(math.isfinite(x) and math.isfinite(y), "Nonfinite polygon coordinate")
            require(record_bounds[0] - 1e-7 <= x <= record_bounds[2] + 1e-7 and record_bounds[1] - 1e-7 <= y <= record_bounds[3] + 1e-7,
                    "Point escapes the polygon projected bounds")
        for start, end in zip(starts, ends):
            require(content[point_base + start * 16:point_base + start * 16 + 16]
                    == content[point_base + (end - 1) * 16:point_base + end * 16], "Unclosed polygon ring")
        records.append({"recordNumber": number, "byteOffset": position, "contentByteOffset": position + 8,
                        "contentBytes": content_size, "recordSha256": digest(shp[position:position + 8 + content_size]),
                        "shapeType": 5, "partCount": part_count, "pointCount": point_count,
                        "projectedBounds": record_bounds, "crs": "EPSG:3395", "unit": "metre"})
        position += 8 + content_size
    require(position == len(shp), "Unexpected trailing geometry records/bytes")
    return records, bounds


def build_records(rows: list[dict], geometries: list[dict], manifest: dict) -> tuple[list[dict], list[dict], dict, dict]:
    source, expected = manifest["source"], manifest["expected"]
    require(len(rows) == len(geometries), "Attribute/geometry feature count mismatch")
    keys = {"region": ("reg_code",), "district": ("reg_code", "dist_code"),
            "council": ("reg_code", "dist_code", "counc_code"),
            "constituency": ("reg_code", "dist_code", "counc_code", "const_code"),
            "division": ("reg_code", "dist_code", "counc_code", "const_code", "div_code")}
    name_fields = dict(zip(keys, ("reg_name", "dist_name", "counc_name", "const_name", "div_name")))
    parent_names = {level: defaultdict(set) for level in keys}
    full_keys, without_division, with_division = set(), defaultdict(list), set()
    divisions_without_constituency = defaultdict(list)
    for row in rows:
        attrs = row["attributes"]
        full = tuple(attrs[field] for field in CODE_FIELDS)
        require(full not in full_keys, "Duplicate full source-code identity")
        full_keys.add(full)
        narrow = tuple(attrs[key] for key in ("reg_code", "dist_code", "counc_code", "ward_code"))
        without_division[narrow].append(row["rowNumber"])
        with_division.add(tuple(attrs[key] for key in ("reg_code", "dist_code", "counc_code", "div_code", "ward_code")))
        division_scope = tuple(attrs[key] for key in ("reg_code", "dist_code", "counc_code", "div_code"))
        divisions_without_constituency[division_scope].append(row)
        for level, fields in keys.items():
            parent_names[level][tuple(attrs[key] for key in fields)].add(attrs[name_fields[level]])
    observed = {"features": len(rows), "regions": len(parent_names["region"]),
                "districts": len(parent_names["district"]), "councils": len(parent_names["council"]),
                "wardKeysWithoutDivision": len(without_division), "wardKeysWithDivision": len(with_division)}
    zanzibar = set(manifest["zanzibarRegionCodes"])
    observed["shehia"] = sum(row["attributes"]["reg_code"] in zanzibar for row in rows)
    observed["mainlandWards"] = len(rows) - observed["shehia"]
    require(observed == expected, "Observed hierarchy counts differ from the pinned source manifest")
    conflicts = {level: [{"codes": list(key), "names": sorted(names)} for key, names in sorted(table.items()) if len(names) > 1]
                 for level, table in parent_names.items()}
    narrow_collisions = [{"codes": list(key), "sourceRows": numbers} for key, numbers in sorted(without_division.items()) if len(numbers) > 1]
    division_context_reuse = [
        {"codes": list(key), "constituencyCodes": sorted({row["attributes"]["const_code"] for row in members}),
         "sourceRows": [row["rowNumber"] for row in members]}
        for key, members in sorted(divisions_without_constituency.items())
        if len({row["attributes"]["const_code"] for row in members}) > 1]
    staged, quarantine, reasons = [], [], Counter()
    for row, geometry in zip(rows, geometries):
        attrs = row["attributes"]
        source_codes = [attrs[key] for key in CODE_FIELDS]
        identity = digest(canonical([source["namespace"], source["version"], source["archiveSha256"], source_codes]).encode())
        issues = []
        if any(not attrs[level + "_name"].strip() for level in LEVELS):
            issues.append("missing_source_name")
        for level, fields in keys.items():
            if len(parent_names[level][tuple(attrs[key] for key in fields)]) > 1:
                issues.append(level + "_scope_has_multiple_names")
        record = {"id": source["namespace"] + ":feature:" + identity,
                  "kind": "statistical_shehia" if attrs["reg_code"] in zanzibar else "statistical_ward",
                  "status": "quarantined" if issues else "staging_unverified",
                  "sourceComponents": {level: {"code": attrs[level + "_code"], "name": attrs[level + "_name"]} for level in LEVELS},
                  "sourceAttributes": attrs,
                  "sourceFeature": {"archiveSha256": source["archiveSha256"], "version": source["version"],
                                    "member": manifest["layerStem"] + ".dbf", "rowNumber": row["rowNumber"],
                                    "byteOffset": row["byteOffset"], "recordSha256": row["recordSha256"]},
                  "geometryReference": {"archiveSha256": source["archiveSha256"], "member": manifest["layerStem"] + ".shp", **geometry},
                  "existingPlaceId": None, "locationUuid": None, "activationAllowed": False,
                  "certifiedLegalBoundary": False, "topologicalValidityChecked": False}
        if issues:
            record["reasons"] = sorted(issues)
            reasons.update(issues)
            quarantine.append(record)
        else:
            staged.append(record)
    staged.sort(key=lambda row: row["id"])
    quarantine.sort(key=lambda row: row["id"])
    audit = {"observed": observed, "stagedFeatures": len(staged), "quarantinedFeatures": len(quarantine),
             "quarantineReasons": dict(sorted(reasons.items())),
             "ambiguousParentScopes": {level: len(value) for level, value in conflicts.items()},
             "wardCodeCollisionsWithoutDivision": len(narrow_collisions),
             "divisionCodeCollisionsWithoutConstituency": len(division_context_reuse),
             "fullSourceIdentityCount": len(full_keys),
             "objectIdDistinctCounts": {key: len({row["attributes"][key] for row in rows}) for key in ("OBJECTID", "OBJECTID_1")},
             "existingIdentifiersAssigned": 0, "topologicalValidityChecked": False}
    return staged, quarantine, audit, {"ambiguousParentScopes": conflicts, "wardCodeCollisionsWithoutDivision": narrow_collisions,
                                       "divisionCodeCollisionsWithoutConstituency": division_context_reuse}


def publish(output: Path, archive: Path, source_manifest: dict, components: list[dict], bounds: tuple,
            staged: list[dict], quarantine: list[dict], audit: dict, issues: dict) -> None:
    output = output.resolve()
    require(not output.is_relative_to(ROOT) and output != archive.resolve(), "Output must be outside the tooling checkout and source archive")
    require(not output.exists(), "Output already exists; use a new directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".nbs-ward-stage-", dir=output.parent))
    try:
        for name, rows in (("staged.ndjson", staged), ("quarantine.ndjson", quarantine)):
            with (temporary / name).open("w", encoding="utf-8", newline="\n") as handle:
                for row in rows:
                    handle.write(canonical(row) + "\n")
        for name, value in (("audit.json", audit), ("scope-code-issues.json", issues)):
            (temporary / name).write_text(canonical(value) + "\n", encoding="utf-8")
        outputs = ("staged.ndjson", "quarantine.ndjson", "audit.json", "scope-code-issues.json")
        release = {"schemaVersion": 1, "contract": "mtaa-nbs-ward-staging-v1", "source": source_manifest["source"],
                   "sourceManifestCanonicalSha256": digest(canonical(source_manifest).encode()), "components": components,
                   "geometry": {**source_manifest["geometry"], "projectedBounds": bounds,
                                "coordinatesTransformed": False, "verticesCopied": False,
                                "topologicalValidityChecked": False, "certifiedLegalBoundaries": False},
                   "sourceRights": source_manifest["sourceRights"],
                   "publicationAllowed": False, "activationAllowed": False,
                   "outputSha256": {name: digest((temporary / name).read_bytes()) for name in outputs}}
        (temporary / "manifest.json").write_text(canonical(release) + "\n", encoding="utf-8")
        output.mkdir()
        linked = []
        try:
            for name in (*outputs, "manifest.json"):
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


def run_import(archive: Path, output: Path, manifest_path: Path = DEFAULT_MANIFEST) -> dict:
    manifest = load_manifest(manifest_path)
    parts, component_hashes = read_archive(archive, manifest)
    verify_projection(parts, manifest)
    stem = manifest["layerStem"]
    rows = parse_dbf(parts[stem + ".dbf"], manifest)
    geometries, bounds = parse_geometry(parts[stem + ".shp"], parts[stem + ".shx"], manifest["expected"]["features"])
    staged, quarantine, audit, issues = build_records(rows, geometries, manifest)
    publish(output, archive, manifest, component_hashes, bounds, staged, quarantine, audit, issues)
    return audit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    args = parser.parse_args()
    try:
        report = run_import(args.archive, args.output, args.manifest)
    except (NbsImportError, OSError, ValueError, KeyError, TypeError, struct.error, zipfile.BadZipFile, ET.ParseError) as exc:
        parser.exit(1, f"NBS staging stopped: {exc}\n")
    print(canonical(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
