# Review-only reconciliation with an external reference hierarchy

`scripts/geography/reconcile_mtaa_reference.py` creates an auditable candidate
queue from a verified Mtaa staging release and a separately supplied reference
snapshot. It never assigns a canonical place, copies a listing UUID, infers a
council from a postal district, or approves publication.

## Inputs

First run the [legacy import](MTAA_LEGACY_IMPORT.md) and retain its release
manifest SHA-256 independently in the audit receipt. The reconciler requires that
independent pin before trusting the manifest's output checksums. Editing both
staging records and their self-reported hashes therefore cannot substitute a
different release. It also verifies the staging manifest against the checked-in
source manifest, verifies the checksums
of all three staging outputs, and checks source-record IDs against their
normalized identity. Quarantine records remain excluded.

The reference is a JSON object with `metadata`, `regions`, `councils` and `wards`:

- `metadata` declares `country: "TZ"` and a nonempty `version`.
- A region has an existing `id` and `name`.
- A council has an existing `id`, `name` and `regionId`.
- A ward/shehia has an existing `id`, `name`, `councilId`, and `kind` of `ward` or
  `shehia`.

Duplicate IDs, missing parents and invalid kinds stop reconciliation. The
reference SHA-256 must be supplied explicitly. Parsing uses the verified byte
buffer, not a second file read. Every supplied reference ID is preserved as-is.
The reference may still be provisional: its metadata and reuse notes remain in
the output provenance. A checksum is an integrity pin, not certification of
accuracy or source rights.

The existing Makazi provisional reference file is not copied into this public
repository. Its current checksum is
`c5b990b90058aa706c555121517cdae39363b57e0d1e843d42f46492a597600b` and its version is
`2022-PHC-derived-v0.1`.

## Evidence-based reference exclusions

`data/tanzania/census-2022-reference-exclusions.json` records three existing
reference IDs whose source rows are council aggregates misclassified as shehia.
The finding comes from the [official NBS Zanzibar administrative report, PDF
page 38](https://www.nbs.go.tz/uploads/statistics/documents/en-1705484561-Administrative_units_Population_Distribution_Report_Tanzania_Zanzibar_volume1c.pdf#page=38).
The finding file pins the affected reference snapshot and records exact IDs,
reasons, evidence URLs and locators.

Pass the file when reviewing that snapshot. Exclusions remove those IDs from
candidate generation only. They do not delete them from the input, renumber
existing IDs, alter listings, or supply replacement crosswalks. A checksum
mismatch, unknown exclusion ID or missing evidence stops the run.

## Explicit region label review alias

`data/tanzania/legacy-region-review-aliases.json` contains one narrow alias for
the legacy pair `DAR-ES-SALAAM` / postal prefix `11` and the existing reference
region `tz2022:r:dar-es-salaam`, named `Dar Es Salaam`. The registry pins both
the legacy source manifest and reference checksum and links the original CSV
and [official TCRA regional postcode publication](https://www.tcra.go.tz/services/publication-of-postcode-list),
which lists Dar Es Salaam with the 11000 regional postcode.

The alias is explicitly limited to review-candidate region selection. It cannot
override an existing exact region name match, and an unknown source pair,
changed target name/ID or mismatched input fingerprint stops the run. It does
not add generic punctuation removal, modify source names, map postal districts
to councils, or approve any ward or UUID assignment. The output records the
alias ID and `regionMatch: "explicit_review_alias"` for every affected scope.

## Command

Python 3.10 or newer is sufficient; no external package is required.

```sh
python3 scripts/geography/reconcile_mtaa_reference.py \
  --staging /tmp/mtaa-legacy-staging-20261202 \
  --staging-manifest-sha256 f40b0d3f59b6047df6b60a01d5c1da6f023b3136563ad6e480ac1e500c2990ab \
  --reference /path/to/external/census-2022.json \
  --reference-sha256 c5b990b90058aa706c555121517cdae39363b57e0d1e843d42f46492a597600b \
  --reference-exclusions data/tanzania/census-2022-reference-exclusions.json \
  --region-review-aliases data/tanzania/legacy-region-review-aliases.json \
  --output /tmp/mtaa-reference-review-20261202
```

The output must be a new directory outside this checkout and the input staging
directory. Existing files are never overwritten. `manifest.json` is published
last as the completion marker.

## Matching and output

The tool groups legacy records into postal ward scopes using all six source
hierarchy fields: region name/prefix, postal district name/prefix, ward name and
postcode. The derived `legacyPostalWardId` is source-scoped and stable across row
reorder. Each scope retains every contributing source record ID.

Candidates require exact ward name equality within an exact-name or explicitly
registered review-alias region scope. Name equality uses the same versioned
NFKC, case-folding and whitespace normalization as the importer. There is no
edit-distance correction, general punctuation removal, postcode match, or
district to council conversion. Reference council labels remain visible for
human review. Same-named wards in several councils remain multiple candidates.

Each `review-candidates.ndjson` record has one descriptive candidate status:

| Status | Meaning |
| --- | --- |
| `single_name_candidate` | Exactly one same-name reference candidate within the selected review region scope. |
| `ambiguous_ward` | Several ward/shehia candidates remain within the region. |
| `ambiguous_region` | The reference itself contains several regions with the same normalized name. |
| `unmatched_region` | No reference region has the exact normalized legacy region name. |
| `unmatched_ward` | A region name matches but no eligible ward/shehia name does. |

Every status still has `reviewState: "pending_review"`,
`selectedReferenceId: null`, `administrativeCrosswalk: null` and
`activationAllowed: false`. One candidate is not an approved match. The output
manifest also has `publicationAllowed: false` and `activationAllowed: false`.

`audit.json` summarizes the queue. `manifest.json` records the input release and
reference checksums, source metadata, exclusion evidence, matching rule and
output checksums. No reference file is modified. Repeating the run with the same
inputs produces the same output bytes.

## Initial review queue

Using the pinned 68,571-row legacy source, its 67,920 staged unverified records,
the provisional reference checksum above, the three evidence-based exclusions
and the explicit Dar region review alias produced:

| Measure | Count |
| --- | ---: |
| Legacy postal ward scopes | 3,875 |
| Single name candidates | 3,607 |
| Ambiguous ward scopes | 116 |
| Unmatched ward scopes | 152 |
| Unmatched region scopes | 0 |
| Scopes using the explicit Dar region review alias | 102 |
| Candidate references, including ambiguous alternatives | 3,842 |
| Approved assignments | **0** |

Without the optional alias, 102 scopes remain unmatched because their source
label is `DAR-ES-SALAAM`. The one explicit alias lets 99 of those scopes produce
single-name ward candidates; three still have no matching ward name. Raw source
labels remain unchanged, the audit records all 102 alias applications, and all
candidates still require review.

These are reconciliation-workload counts, not verified national coverage or
counts of production-ready places. The legacy source does not cover Zanzibar;
the reference exclusions therefore do not repair that coverage gap.

## Verification

```sh
python3 -m unittest discover -s scripts/geography -p 'test_*.py' -v
```

Tests cover ambiguity, same names in different regions, preserved IDs,
nonassignment of single matches, absent postcode/fuzzy inference, evidence
exclusions, malformed references, changed input bytes or self-reported hashes,
source/reference-bound aliases, stable scopes and reproducible output. A
production crosswalk must be reviewed under the separate
UUID crosswalk contract; this candidate format is deliberately not such a
crosswalk.
