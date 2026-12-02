# Offline NBS 2022 ward archive staging

`scripts/geography/import_nbs_wards.py` validates a separately acquired,
checksum-pinned NBS ward archive and creates source-scoped staging records. It
preserves administrative code components and geometry provenance without
assigning existing `tz2022` identifiers, location UUIDs or booking coordinates.

The importer has no network, database, publish or activation command. It uses
only Python 3.10+ standard-library modules. Acquiring the public archive and
resolving source reuse terms are separate operations.

## Pinned input

The source contract is
[`nbs-2022-ward-source-manifest.json`](../../data/tanzania/nbs-2022-ward-source-manifest.json).
It records the [official public ZIP URL](https://www.nbs.go.tz/uploads/statistics/documents/en-1714652282-TANZANIA_2022PHC_WARD_SHAPEFILES.zip),
its exact 10,419,963-byte length and SHA-256:

```text
a81eecf5021d1904d2d57a3c5ea40b8c3f538cd5b227e8d68a302653a6d1466e
```

It also pins all eight member names and expanded lengths, the 17-field DBF
schema, UTF-8 encoding, string code widths, projected CRS and hierarchy counts.
The inspected archive contains 4,344 statistical polygons: 3,956 mainland wards
and 388 Zanzibar shehia, in 31 regions, 150 districts and 195 councils. These are
observations of the pinned 2022 census geography, not a claim of current legal
boundaries.

The original [inspection evidence](../../data/tanzania/nbs-2022-ward-archive-inspection.json)
and [source rights inventory](AUTHORITATIVE_SOURCES.md) remain separate records.
Neither a checksum nor successful parsing grants redistribution rights.

## Run

Acquire and retain the exact archive outside this checkout using the source
acquisition instructions in [AUTHORITATIVE_SOURCES.md](AUTHORITATIVE_SOURCES.md).
Then run:

```sh
python3 scripts/geography/import_nbs_wards.py \
  --archive /path/outside/checkout/nbs-2022-wards.zip \
  --output /tmp/mtaa-nbs-2022-staging
```

The output directory must be new and outside the tooling checkout. Existing
output is never overwritten. The importer prepares complete files in a temporary
directory, exclusively creates the destination and links each file without
replacing existing names. `manifest.json` is published last as the completion
marker. Invalid input stops before output is created.

Raw ZIPs, acquired attributes, geometry and generated NDJSON are not committed
to this repository. The manifest and audit evidence are sufficient to identify
which external bytes a run used.

## Validation boundaries

The archive is read once with an 80 MiB compressed-input limit. Parsing consumes
the exact byte buffer whose SHA-256 was verified. The importer checks the exact
member inventory, rejects duplicate or unsafe paths, directories, symlinks,
encryption and unsupported compression methods, and never extracts member paths.
Expanded data is bounded to 300 MiB overall and 200 MiB per member; compression
ratios above 250 are rejected. ZIP reads validate member integrity before parsing.

The DBF parser validates its version, field descriptors, record length and count,
active record markers, UTF-8 values and trailing bytes. Code fields must have the
observed ASCII digit widths. DBF space padding is removed without converting
codes to numbers or normalizing spelling/case. Raw-record hashes and offsets
retain exact byte provenance.

The actual `.prj` is **WGS 1984 World Mercator, EPSG:3395, in metres**. It is
compared with the supported WKT, and the embedded projected-coordinate metadata
must also identify EPSG:3395. Unknown encodings, projections, missing authority
evidence and DTD/entity metadata are rejected. The import does not rely on the
GIS landing page's different Arc 1960 description.

SHP and SHX headers, lengths, record numbers and offsets must agree. Every record
must be a two-dimensional Polygon, type 5, with valid part/point arrays, finite
projected coordinates, consistent bounds and closed rings. DBF, SHP and SHX
feature counts must match. Bounds containment uses a tolerance of one ten-millionth
of a metre to accommodate floating-point representation; it is not a statement
of survey precision. The point budget is 15 million per archive.

These checks follow the public [Esri shapefile format specification](https://www.esri.com/library/whitepapers/pdfs/shapefile.pdf).
They establish structural consistency only. They do not check self-intersection,
ring winding, holes, overlaps, gaps, survey accuracy or legal boundary status.
`topologicalValidityChecked` and `certifiedLegalBoundary` therefore remain false.

## Identity and source scope

Each feature retains six code/name pairs:

| Component | Code width |
| --- | ---: |
| Region | 2 |
| District | 2 |
| Council | 2 |
| Constituency | 1 |
| Division | 1 |
| Ward/shehia | 3 |

Values remain strings, including leading zeroes. The feature ID hashes the
source namespace, source version, archive SHA-256 and all six code components.
It is stable for repeated runs of those inputs and deliberately changes for a
different source archive/version. It is not an official national identifier or
an existing application place ID. ArcGIS `OBJECTID` fields are retained as source
attributes but are not used as global identities.

Omitting division scope produces five colliding ward-code groups in this source.
The importer reports them and retains distinct full source identities. It fails
if the complete six-component feature identity is duplicated. The pinned counts
also verify 4,339 shortened ward-code groups versus 4,344 groups with division.

Names attached to source parent-code scopes are audited separately. Division
names use the full observed region/district/council/constituency/division context.
Reuse of a shortened division key across constituencies is reported separately;
it does not quarantine distinct full source contexts. Conflicting names within a
full parent context or missing source names quarantine every affected feature
instead of selecting a first/last winner. These scopes preserve the observed
source context; they do not assert a universal or current legal hierarchy of
electoral constituencies and administrative units.

## Outputs

| File | Contents |
| --- | --- |
| `staged.ndjson` | Structurally valid, unverified source features without detected parent-name issues. |
| `quarantine.ndjson` | Complete features and reasons requiring source review. |
| `scope-code-issues.json` | Parent-name ambiguities and shortened ward/division-code collisions. |
| `audit.json` | Observed counts, staging/quarantine totals, distinct object IDs and identity checks. |
| `manifest.json` | Source/manifest/component/output hashes, projected geometry metadata and reuse status. |

Each source feature includes its DBF row number, byte offset and raw-record hash.
Its geometry reference identifies the SHP member, record number, byte offset,
content length, raw-record hash, polygon part/point counts and projected bounds.
Vertices are not copied and no coordinate transformation is performed. The
projected bounds are not latitude/longitude pairs.

Every feature has `existingPlaceId: null`, `locationUuid: null` and
`activationAllowed: false`. The release also has `publicationAllowed: false`.
This staged source does not change any consumer's IDs, location assignments or
saved selections.

## Tests and next use

```sh
python3 -m unittest discover -s scripts/geography -p 'test_import_nbs_wards.py' -v
```

The synthetic tests exercise complete ZIP/DBF/SHP/SHX fixtures, leading zeroes,
division collisions with and without constituency context, parent ambiguity, duplicate full identities, source hash
checks, unsafe ZIP members, compression expansion, schema and count mismatches,
unknown projection/encoding, geometry corruption, nonfinite points, unclosed
rings, stable output and protected destinations. Release verification also runs
the real pinned official archive and compares two runs' output hashes.

The next reconciliation layer can compare this complete source evidence with
the immutable application reference while preserving both identifier systems.
All resulting crosswalks require review under the separate
[UUID contract](APP_ADOPTION_AND_UUID_CROSSWALK.md). Source reuse permission,
reference retirement/version handling, topology validation and application
activation remain explicit subsequent steps.
