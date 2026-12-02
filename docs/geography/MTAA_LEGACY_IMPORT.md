# Mtaa legacy source: reproducible staging import

This importer turns the existing Mtaa CSV source into an auditable, offline
staging dataset. It does not make the legacy names current or authoritative. It
does not modify Makazi's `tz2022` identifiers, listing UUID relationships, search
API, database, or published location catalogue.

## Source and coverage

The input is `bmmateru/mtaa` at commit
`dbaa4b932be2573fc14817e2f9086cb5e9ee3a08`. The checked-in
`data/tanzania/mtaa-legacy-source-manifest.json` pins the full commit and SHA-256
checksum and row count of each of its 26 CSV files. No CSV or generated bulk
dataset is added by this tooling; the original locations/ CSV files remain unchanged.

The source has 68,571 rows covering 26 mainland region labels. It omits the five
Zanzibar regions and therefore does not provide the 31-region coverage of
Makazi's provisional 2022 census reference hierarchy. It supplies no coordinates
or certified boundaries. Counts in this document describe this pinned legacy
snapshot, not current national coverage.

Source references:

- [Pinned Mtaa repository](https://github.com/bmmateru/mtaa/tree/dbaa4b932be2573fc14817e2f9086cb5e9ee3a08)
- [Mtaa source explanation](https://github.com/bmmateru/mtaa/blob/dbaa4b932be2573fc14817e2f9086cb5e9ee3a08/README.md)
- [Pinned upstream comparison](https://github.com/HackEAC/tanzania-locations-db/tree/6bc2e1fdda43059efb86b7abb172dc09b8ecb675)
- [NBS 2022 administrative units report](https://www.nbs.go.tz/uploads/statistics/documents/en-1701704402-Administrative_units_Population_Distribution_Report_Tanzania_volume1a.pdf)
- [Official TCRA postcode search](https://www.tcra.go.tz/services/postcodes)
- [TCRA postcode publication](https://www.tcra.go.tz/services/publication-of-postcode-list)
- [TCRA 2024 National Postcode Allocation Plan](https://www.address.tcra.go.tz/download/sw-1719951113-National%20Postcode%20Allocation%20Plan%2C%20June%202024.pdf)

## Run the import

Requires Python 3.10 or newer and Git. There are no Python packages, database
credentials, network requests, or application runtime dependencies in the
importer. Obtaining the public source checkout is a separate, explicit step.

```sh
git clone https://github.com/bmmateru/mtaa.git /tmp/mtaa-legacy-source
git -C /tmp/mtaa-legacy-source checkout dbaa4b932be2573fc14817e2f9086cb5e9ee3a08
python3 scripts/geography/import_mtaa_legacy.py \
  --source /tmp/mtaa-legacy-source \
  --output /tmp/mtaa-legacy-staging-20261202
```

The output directory must be new and outside both the source-snapshot and tooling
checkouts. Existing output is never overwritten. The importer verifies the Git
commit, exact CSV inventory, every file checksum, recognized header, CSV syntax
and expected row counts before writing output. It rejects unsupported headers
instead of interpreting arbitrary positional fields. CSV parsing consumes the
verified bytes directly, so a subsequent source-file mutation cannot change the
imported data. It prepares all files in a temporary directory, exclusively
creates the output directory, and links the completed files without replacing
existing names. `manifest.json` is published last as the completion marker.

The CLI exits nonzero for an invalid source or output destination. Quality issues
within the correctly pinned source produce quarantine records and a successful
audit; they do not silently disappear.

## Output contract

| File | Meaning |
| --- | --- |
| `staged.ndjson` | One unverified record per normalized source identity that has no detected quarantine reason. |
| `quarantine.ndjson` | Complete records and source references with every detected reason. |
| `audit.json` | Input, duplicate, staged and quarantine counts, relation conflicts and blank fields. |
| `manifest.json` | Pinned source, input checksums, output checksums, canonical source-manifest hash, coverage, field meanings and license provenance. |

Every record is a `legacy_postal_path`, with status `staging_unverified` or
`quarantined`. `administrativeCrosswalk` and `coordinates` are explicitly null.
`publication.allowed` is always false in the output manifest. Passing the audit
means a row is usable for further review, not approved for public deployment.

All eight fields retain their source strings. Postcodes stay strings, including
leading zeroes; they are never converted to integers or corrected by edit
distance. A row retains source file, CSV record number, physical line start/end
and raw fields. Quoted commas, escaped quotes and multiline fields are parsed
with Python's CSV reader. Physical line numbers are not treated as row identity.

IDs have the form `mtaa-legacy-v1:record:<sha256>`. The digest covers the source
namespace and all eight normalized fields, including every parent name and
postal code. Normalization is explicitly versioned:
`unicode-nfkc-casefold-collapse-whitespace-v1`. IDs remain stable when rows are
reordered or a new source snapshot contains an unchanged record. A changed name
or postcode produces a different source identity and requires a reviewed
crosswalk if continuity is desired. These IDs are not government identifiers.

Duplicate rows are grouped by this identity, while every raw source reference is
retained. The lexicographically smallest raw field tuple supplies the
representative `fields`, so reversing duplicate rows cannot change the selected
spelling. Different raw spellings within a normalized group appear in `aliases`.
The importer does not invent aliases between different names. Output records are
sorted by ID; JSON keys, source references and reasons are deterministically
ordered. Repeating an import of the same bytes and manifest produces identical
files. The canonical source-manifest hash covers sorted, compact UTF-8 JSON and
therefore does not depend on its indentation.

## Postal and administrative meanings

`postalDistrictName` is deliberately separate from a census council. Neither
postal district names nor postcodes establish an administrative crosswalk.
`streetOrVillageName` and `placeOrHamletName` preserve the source's `STREET` and
`PLACES` fields without asserting a legal mtaa, village or hamlet type.

The source uses two-digit district prefixes in Dar es Salaam and three-digit
district prefixes elsewhere. Its Dar region prefix `11` contains postal district
prefixes `11`, `12`, `14`, `15`, `16` and `17`. The manifest records that source
convention explicitly. TCRA's allocation plan describes the distinction between
Dar's postcode regions and administrative districts; the importer does not flag
all of those valid source conventions as errors.

For other rows, district/region prefix discrepancies and ward/district prefix
discrepancies are quarantined. Ward postcodes must have exactly five ASCII
digits. A region, district or ward name with multiple codes, or a code with
multiple names under the same parent scope, quarantines every affected record.
There is no first-row or last-row winner. Same-named wards under different
districts remain separate.

## Reproduced audit of the pinned source

| Measure | Count |
| --- | ---: |
| CSV files | 26 |
| Input rows | 68,571 |
| Duplicate rows with exact raw fields | 123 |
| Duplicate rows after trimming and case folding | 123 |
| Duplicate rows after the full versioned normalization | 124 |
| Unique normalized identities | 68,447 |
| Staged unverified records | 67,920 |
| Source rows retained by staged records | 68,044 |
| Quarantined records / source rows | 527 / 527 |
| Blank `STREET` values | 279 |
| Blank `PLACES` values | 4,202 |

The additional normalized duplicate is in `morogoro.csv`, physical lines 3698
and 3701: the `MAKERERE "B"` place label differs only in internal whitespace.
The previously reported “123 normalized duplicates” applies to the simpler
trim/case comparison, not the versioned normalization used here.

Quarantine reasons overlap; the following counts must not be added together:

| Reason | Affected source rows |
| --- | ---: |
| Non-five-digit ward postcode | 7 |
| Known Arusha difference from upstream | 5 |
| Ward/district prefix discrepancy | 32 |
| Both locality fields empty | 1 |
| Ward name has multiple codes | 288 |
| Ward code has multiple names | 256 |

There are 22 ward-name scopes with multiple codes and 26 ward-code scopes with
multiple names. No equivalent region or district name/code conflicts were found
in this pinned snapshot.

The seven malformed codes are `678010` in `morogoro.csv` lines 3742–3748. The 32
prefix discrepancies are `73733` under Kyela's `537` prefix (three rows) and
`57731` under Songea's `572` prefix (29 rows). The importer preserves these
values for review without selecting a replacement.

`arusha.csv` lines 82–86 contain `SOKON 2` through `SOKON 6`, all at postcode
`23115`; the pinned upstream has `SOKON 1` at those same locations. These are the
only differing CSV rows between the two pinned repositories. The manifest pins
each affected record by normalized content digest and links its upstream
evidence. This is a discrepancy requiring source review, not permission to
automatically rewrite the ward name.

## Source permissions and publication boundary

Mtaa declares an MIT license for its software. Its README attributes the source
data to `HackEAC/tanzania-locations-db`, whose pinned repository contains a GNU
GPL version 3 license. Both license references and file checksums are retained
separately in the manifest. The new importer is independently written and does
not execute or copy the upstream conversion script.

Those repository licenses do not by themselves establish the terms for an
authoritative TCRA national address data release. This audit found the official
postcode search and publication resources, but did not establish a definitive
bulk-data redistribution grant. The manifest therefore records authoritative
reuse as unresolved. This records the evidence available to the importer; it is
not a legal conclusion that reuse is prohibited.

Before a production dataset is derived from this staging output, the next
required inputs are an applicable source reuse grant, current authoritative
administrative reconciliation including Zanzibar, and a reviewed crosswalk that
preserves existing Makazi identifiers and listing relationships. This tool has
no database write or publish command. It does not convert source names into
verified search scopes, certify boundaries, or broaden an exact user selection.

## Verification

```sh
python3 -m unittest discover -s scripts/geography -p 'test_import_mtaa_legacy.py' -v
```

The focused tests cover quoted and multiline CSV, unknown headers, malformed CSV,
complete duplicate provenance, stable IDs across reorder, separate parent
scopes, exact postcode strings, conflict quarantine, Dar's explicit postal
exception, checksum and inventory failures, post-checksum source mutation,
content-pinned source discrepancies, unverified publication status,
deterministic duplicate spellings, output creation races and protected destinations.

For a release verification, run the tests and the complete 26-file import in the
approved cloud sandbox against the checked-in manifest. Retain the generated
audit and output hashes as evidence. The import is an offline tool; it requires
no Vercel preview deployment or application build to exercise its behavior.
