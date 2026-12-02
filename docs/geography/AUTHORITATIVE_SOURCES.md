# Tanzania authoritative sources and reconciliation

Checked 2 December 2026. The machine-readable registry is
[`data/tanzania/tanzania-authority-source-registry.json`](../../data/tanzania/tanzania-authority-source-registry.json).
It distinguishes source authority, the release date, inspected bytes, project
approval and observed upstream terms.

## Founder approval recorded

On 2026-12-02 the repository owner confirmed: “It’s approved and it’s open source”.
The [approval record](../../data/tanzania/source-use-approval-2026-12-02.json)
records this decision for the continuing Mtaa source reconciliation, release and
shared-application integration work. The repository’s existing MIT software
license and all existing attribution remain intact.

Project-use approval is now recorded as approved. The source-specific observations
below remain provenance records, including the difference between software
licensing and each upstream data source’s published terms. No external agreement
number or additional source-specific SPDX license has been invented.

The remaining staging states concern data reconciliation and verified application
mappings. Conflicting source names, statistical dates and coordinate limitations
remain visible; this approval does not select a preferred ambiguous record or
assign an existing application ID.
## What is available and verified

| Source | Verified evidence | Intended next use |
| --- | --- | --- |
| [NBS 2022 PHC ward shapefiles](https://www.nbs.go.tz/statistics/topic/gis) | Public ZIP acquired without a terms gate: 10,419,963 bytes, 4,344 polygons, 31 regions, 150 districts, 195 councils. Includes 3,956 mainland wards and 388 Zanzibar shehia. | Separate, checksum-pinned statistical geography staging; reviewed crosswalk candidates. |
| [NBS geography metadata](https://microdata.nbs.go.tz/index.php/catalog/49/study-description) | Catalog reference `TZA-NBS-PHC-2020-ShapeFilesv01`, version 0.1, collection through May 2022. Public metadata JSON acquired and hashed. | Provenance, source vocabulary and coverage claims. |
| [NBS/OCGS administrative reports](https://www.nbs.go.tz/statistics/subtopic/administrative-reports) | Zanzibar Volume 1C read and acquired. Its Mjini shehia table has 56 rows. National Volume 1A was linked but not acquired in this review. | Independent table evidence for names, parent scope and aggregate-row exclusions. |
| [TCRA live postcode directory](https://www.tcra.go.tz/services/postcodes) | Page displays 85,125 rows and PDF/CSV controls. Dataset version, full export URL, unique ward count and Zanzibar coverage are unverified. | Acquire and pin the public export; retain postal and administrative hierarchies separately. |
| [TCRA July 2026 allocation plan](https://www.tcra.go.tz/publications/communication-sector-plans/national-postcode-allocation-plan-2026) | Version 1.10, 36 pages, official PDF acquired and hashed. | Current postcode syntax, category and allocation rules. Retain the legacy import's June 2024 provenance. |
| [Zanzibar local-government ministry](https://tamisemim.go.tz/kuhusu-sisi-zaidi) | States 388 shehia, 259 in Unguja and 129 in Pemba, within 11 local authorities; no effective date observed. | Corroboration, not a substitute for a versioned register or geometry release. |

Full hashes and acquisition records are in the registry and
[`official-documents-acquisition.json`](../../data/tanzania/official-documents-acquisition.json).
The separate TNADA map-package download is recorded as **not acquired**: its
[retrieval terms](https://microdata.nbs.go.tz/index.php/catalog/49/get-microdata)
require written agreement for redistribution or sale and specify research purposes.
No agreement was accepted or bypassed. The applicability of those terms to the
separate public GIS ZIP is unresolved. NBS also publishes a
[reserved-copyright notice](https://www.nbs.go.tz/pages/copyright-statement).

## What the downloaded NBS bytes actually contain

The ZIP SHA-256 is:

```text
a81eecf5021d1904d2d57a3c5ea40b8c3f538cd5b227e8d68a302653a6d1466e
```

[`nbs-2022-ward-archive-inspection.json`](../../data/tanzania/nbs-2022-ward-archive-inspection.json)
records its component inventory, DBF schema, counts and geometry headers. ZIP reads
were bounded to 80 MiB compressed and 300 MiB expanded; archive members were read
without extracting their paths. No raw attribute table or geometry is committed.

The actual `.prj` describes **WGS 1984 World Mercator in metres**; embedded XML
identifies **EPSG:3395**. The GIS landing page's Arc 1960 wording does not describe
this archive. A future GeoJSON pipeline must explicitly transform coordinates to
the intended geographic CRS before calculating display bounds. Header and record
inspection does not establish topology quality or legally certified boundaries.
Volume 1C itself describes its maps as statistical-use products.

Keep `reg_code`, `dist_code`, `counc_code`, `const_code`, `div_code` and `ward_code`
as source strings. Their observed lengths are 2, 2, 2, 1, 1 and 3 characters;
leading zeroes matter. Codes are scoped. `ward_code` alone has only 138 distinct
values. Even `(reg_code, dist_code, counc_code, ward_code)` identifies only 4,339
groups for 4,344 features. Adding `div_code` produces 4,344 unique keys in these
bytes. Preserve the constituency component too, and validate uniqueness on every
new release. Neither an observed composite nor an ArcGIS row number is proof of
a stable national identifier.

The five collisions are recorded explicitly in
[`nbs-2022-code-collisions.json`](../../data/tanzania/nbs-2022-code-collisions.json).
They must not be collapsed by a join that omits division scope.

## Confirmed Zanzibar reference defect

The immutable raw `2022-PHC-derived-v0.1` application snapshot has 391 shehia.
Active API releases can apply a versioned retirement overlay while retaining
that raw file and its checksum; consumers must use the active release's coverage
and retirement contract rather than treating every raw row as selectable.
Three records under Mjini
Municipal Council are council-summary names: `Mjini`, `Magharibi A`, and
`Magharibi B`. In official Volume 1C, Table 3.0 on printed page 25 (PDF page 38)
contains the council totals; Table 3.1 immediately below starts the actual list
of 56 Mjini shehia and continues on the following page. The downloaded archive
independently contains 56 Mjini features and 388 shehia nationally.

[`census-2022-reference-exclusions.json`](../../data/tanzania/census-2022-reference-exclusions.json)
pins the affected snapshot hash and exact IDs. The reconciler excludes them from
new candidates without modifying that input or assigning replacement IDs. Any
application correction should separately record those IDs as deprecated, preserve
all remaining identifiers, bump the snapshot version, and require an explicit
choice before changing a saved selection from shehia to council.

## Postal and administrative identities

The 2026 TCRA plan covers five-digit codes for administrative areas, post offices,
government offices, landmarks and temporary activities. A syntactically valid
postcode therefore does not prove a ward identity. Dar es Salaam has a distinct
postal allocation structure. A directory district label must not be silently
equated to an NBS council or used as a national key.

The plan labels the document suitable for public access or distribution. That
statement applies to the plan; it does not establish permission to redistribute
the entire live directory or a commercial combined database. Maintain separate
source-specific permission records and acquisition hashes.

## Acquire the source and run the staging adapter

The [offline NBS staging adapter](NBS_WARD_STAGING.md) now validates and stages
this source while preserving existing `tz2022` and UUID identifiers. Reacquire
the publicly linked ZIP in a temporary
working directory, with an 80 MiB limit and no automatic redirects, then check the
hash above. For example:

```sh
MTAA_SOURCE_WORK="$(mktemp -d)"
curl --fail --proto '=https' --max-time 120 --max-filesize 83886080 \
  --output "$MTAA_SOURCE_WORK/nbs-wards.zip" \
  'https://www.nbs.go.tz/uploads/statistics/documents/en-1714652282-TANZANIA_2022PHC_WARD_SHAPEFILES.zip'
python3 - "$MTAA_SOURCE_WORK/nbs-wards.zip" <<'PY'
import hashlib, pathlib, sys
raw = pathlib.Path(sys.argv[1]).read_bytes()
assert len(raw) <= 83886080
assert hashlib.sha256(raw).hexdigest() == 'a81eecf5021d1904d2d57a3c5ea40b8c3f538cd5b227e8d68a302653a6d1466e'
print('Pinned NBS archive verified; source attribution and data-review states retained.')
PY
```

Run `scripts/geography/import_nbs_wards.py` against that local archive using the
command in [NBS_WARD_STAGING.md](NBS_WARD_STAGING.md). It emits source-versioned
records containing all six code/name components, immutable feature provenance
and a separate projected geometry reference. It rejects changed hashes,
unexpected schemas/counts, duplicate full source identities and malformed
geometry, and quarantines parent-name ambiguities. Every future crosswalk remains
a review candidate; even a unique normalized name is insufficient to assign an
application ID.

Reconcile the 2022 reference and the inspected archive before claiming complete
national coverage: their counts differ, and release dates, administrative changes,
translation and extraction defects must be distinguished. Retain the recorded
founder approval and source attribution when publishing reviewed data. Obtain an appropriately
authorized lower-level release before treating mtaa/village or enumeration-area
names as nationally complete. No source here establishes exact property locations.
