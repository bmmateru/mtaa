# NBS source and application reference reconciliation

`scripts/geography/reconcile_nbs_reference.py` performs a reproducible, offline
comparison of the NBS statistical ward staging release with the immutable
application reference and its explicit retirement overlay. It emits complete
review records for every source feature, every active reference feature, every
retired feature and every council scope. It does not change identifiers, assign
UUIDs, change parents or activate a dataset.

Project-owner source-use approval is recorded in
[`source-use-approval-2026-12-02.json`](../../data/tanzania/source-use-approval-2026-12-02.json).
The remaining differences below concern identity, extraction quality and scope.

## Pinned inputs

[`nbs-reference-review-inputs.json`](../../data/tanzania/nbs-reference-review-inputs.json)
holds independent checksums for the staging manifest, raw reference, retirement
overlay and explicit alias registry. The raw application files are supplied
externally; neither is copied into this repository.

| Input | SHA-256 / version |
| --- | --- |
| Official NBS ZIP | `a81eecf5021d1904d2d57a3c5ea40b8c3f538cd5b227e8d68a302653a6d1466e` |
| NBS source contract with recorded owner approval | `86d9e54445be9e2e9fa41067d51f441d0bccc36e14f4810270fd958a5e1872ed` |
| Staging release manifest | `60e8829e984bbe3a469e9a142f6371b12b2d8b6be5cb8239a15526b6659c5b21` |
| Immutable raw reference | `c5b990b90058aa706c555121517cdae39363b57e0d1e843d42f46492a597600b`, `2022-PHC-derived-v0.1` |
| Retirement overlay | `59079bd1d516798cc820231ad042de3eb2e9514c568799118adb8e7dd7f3fb53`, effective `2022-PHC-derived-v0.2` |

The staging manifest checksum is checked **before** trusting its child hashes.
Both `staged.ndjson` and `quarantine.ndjson` are read from their verified byte
buffers. Rewriting a staged payload and its self-reported manifest hashes cannot
pass the independent release pin. Source IDs are recomputed from the namespace,
version, archive checksum and all six string code components; source rows must
remain complete and unique.

The reference and retirement files are independently pinned. The overlay must
also match the raw snapshot checksum, serialized snapshot checksum and version.
Each retired entry must identify its original ID, name, kind and council exactly,
with evidence and a null replacement. Retired IDs remain visible in their own
report and cannot become active alias targets.

## Matching contract

Normalization uses Unicode NFC, whitespace collapse and case folding. It retains
punctuation and accents. There is no fuzzy matching, postcode matching, generic
punctuation removal, council-type stripping or runtime translation rule.

The common comparison path is region, council, feature kind and ward/shehia name.
The complete NBS district, constituency, division and code context remains in
each source record. The reference has no equivalent district/division structure;
the tool does not invent one or equate a postal district with a census council.

NBS council labels are mainly Kiswahili; the reference labels are mainly English.
[`nbs-reference-review-aliases.json`](../../data/tanzania/nbs-reference-review-aliases.json)
therefore contains **185 explicit literal council comparisons**. Each records the
source code tuple and raw labels, unchanged reference ID and raw labels, literal
type/name comparison, source row evidence, checksums and provenance URLs. The
remaining local name must agree under the declared normalization. The reference
report URL is retained as provenance; these aliases do not claim a fresh PDF
transcription of every council.

Aliases are pending review and scoped to these exact input versions. They cannot
override an exact path match, cross a region, target a retired feature, or allow a
ward alias to cross its council or change kind. Five additional name/type variants
remain outside the alias registry. A match supported by an alias is labelled as
such in every affected review record.

Two collision checks prevent apparent matches from hiding scope differences:

- Repeated source or reference names within a comparison path retain every ID and
  become ambiguous candidates.
- Distinct NBS council code contexts targeting one reference council block child
  crosswalk eligibility even when the children have different names.

Same-kind/name evidence elsewhere in an exact-name region appears as a separate
review hint with both parent paths. It is never promoted to a crosswalk, used to
rename a council, or used to reparent an existing reference ID.

## Verified comparison and count accounting

The compact, machine-readable evidence is
[`nbs-reference-review-findings.json`](../../data/tanzania/nbs-reference-review-findings.json).
The complete generated reports remain outside Git and can be reproduced using
the pinned inputs.

| Measure | NBS source | Active reference |
| --- | ---: | ---: |
| Regions | 31 | 31 |
| Council scopes | 195 | 190 |
| Mainland ward features | 3,956 | 3,940 |
| Zanzibar shehia | 388 | 388 |
| Total ward/shehia features | 4,344 | 4,328 |

The raw reference has 4,331 features. Its three council aggregates misclassified
as shehia are retired by the overlay, leaving 4,328 active features. The NBS input
includes all 4,315 staged features **and all 29 quarantined features**. Excluding
the source quarantine from the comparison would conceal evidence and distort the
coverage arithmetic.

The comparison yields 4,072 full-path candidate edges. Of those, 29 retain their
NBS division-name quarantine and remain ineligible. The other **4,043** are
unambiguous, nonquarantined review pairs. They are not approved mappings.

Source-side differences comprise 200 features in unresolved council paths and
72 names without an exact match inside an aligned council. The reference has 256
active features without a source path candidate. Including quarantine on both
sides leaves 301 source features and 285 reference features outside the 4,043
review pairs: `301 - 285 = 16`.

### Five missing council labels

| NBS council label, rendered in English for this table | Source features | Exact-name evidence in the reference |
| --- | ---: | --- |
| Bagamoyo District | 11 | All 11 names are absent from the Pwani reference region. |
| Makambako Town | 12 | Names appear under Njombe Town. |
| Tanganyika District | 16 | Names appear under Nsimbo District. |
| Itilima District | 22 | Names appear under Bariadi Town. |
| Nyang'hwale District | 15 | Names appear under Geita Town. |

These five source scopes contain 76 features. The comparisons to the four named
reference parents involve 65 source names and 65 existing reference IDs. They
are not exclusive identity matches: competing same-name paths remain attached.
For example, Itilima's `Nkoma` has reference namesakes under both Bariadi Town
and Meatu District. Of the 65 IDs at the named reference parents, 64 lack a
source path candidate under their current reference parent. The remaining ID is
`Mjimwema`: the source distinguishes a ward under Njombe Town from one under
Makambako Town, while the raw reference explicitly records a canonical-key
duplicate collapse. Its retained ID must not be reassigned automatically.

The findings list every such source feature, original source row, unchanged
reference ID and competing path evidence. They do not create new council IDs or
apply any parent change.

### Five unresolved council name/type variants

| Source label component | Reference label | Equal normalized child names |
| --- | --- | ---: |
| Mtwara Mikindani, Municipal | Mtwara Municipal | 18 |
| Kigoma Ujiji, Municipal | Kigoma Municipal | 18 of 19 source features |
| Shinyanga, District | Shinyanga **Distict** Council | 26 |
| **Halmashuari** ya Wilaya ya Mbogwe | Mbogwe District Council | 17 |
| Kaskazini A, **Mji / Town** | Kaskazini A **District** Council | 44 |

None is automatically treated as equivalent. The Kaskazini A type conflict is
especially distinct from a spelling correction. Literal translation accounts
for 185 council review pairs; the 10 remaining source scopes and five remaining
reference councils account for the net council difference: `10 - 5 = 5`.

### The 16-feature net difference

| Region | NBS features | Active reference features | Difference |
| --- | ---: | ---: | ---: |
| Kilimanjaro | 169 | 168 | +1 |
| Pwani | 133 | 122 | +11 |
| Ruvuma | 173 | 172 | +1 |
| Kigoma | 139 | 137 | +2 |
| Njombe | 107 | 106 | +1 |

All other regions have equal feature totals, including the regions whose
council headings differ. Count-compatible findings are the 11 Bagamoyo names,
four additional absent source names (`Kilimanjaro` in Moshi Municipal, `Ruvuma` in
Songea Municipal, `Murungu` in Kibondo District, and `Kigoma` in Kigoma Ujiji
Municipal), and the collapsed second `Mjimwema`.

This arithmetic does not establish every spelling correspondence. The findings
retain 47 aligned-parent groups with unmatched names: 72 source names and 133
reference names. The latter include the 64 cross-parent rows described above;
the remaining names require literal evidence review. The tool never pairs these
lists by edit distance, position or equal counts.

One narrow application correction is separately identified for review:
display `Shinyanga District Council` while preserving the existing
`tz2022:c:shinyanga/shinyanga-distict-council` ID, parent and raw source snapshot.
That spelling-only proposal does not resolve the other council name/type cases
and is not applied by this tool.

## Run

Python 3.10 or later is required; only the standard library and the existing local
importer helpers are used. Start with the approved source manifest and the pinned
archive using [NBS_WARD_STAGING.md](NBS_WARD_STAGING.md), then run:

```sh
python3 scripts/geography/reconcile_nbs_reference.py \
  --staging /path/outside/checkout/nbs-2022-staging \
  --reference /path/outside/checkout/census-2022.json \
  --retirements /path/outside/checkout/census-2022-corrections.json \
  --output /path/outside/checkout/nbs-reference-review
```

The checked-in `--pins` and `--aliases` files are the defaults. Changing source
bytes, retirement data or aliases requires a deliberately reviewed input profile;
do not replace a checksum merely to silence an unexpected mismatch. Repeated runs
with identical pins produce identical output bytes.

| Output | Contents |
| --- | --- |
| `source-review.ndjson` | Every NBS feature, complete source context, provenance, disposition, candidate IDs and separately labelled hints. |
| `reference-review.ndjson` | Every active reference ID and its source candidate/hint evidence. |
| `retired-reference.ndjson` | Every retired ID, original path, evidence and null replacement. |
| `council-review.json` | All source/reference council scopes, region counts and cross-parent name evidence. |
| `discrepancies.ndjson` | Every source/reference feature outside an unambiguous, nonquarantined review pair. |
| `audit.json` | Complete counts, status partitions, identity guards and coverage arithmetic. |
| `manifest.json` | Independent input pins and output checksums; written last as the completion marker. |

The destination must be new and outside the checkout and input staging directory.
Output publication reserves the directory exclusively and links files without
replacing existing names. Invalid input stops before output is created.

Every record remains a pending review or source-quarantined record. Selected
reference IDs, UUID assignments and activation remain unset/false. Projected
geometry references are retained with their source CRS; no vertices or
latitude/longitude are generated.

## Validation and next corrections

```sh
python3 -m unittest discover -s scripts/geography -p 'test_*.py'
```

The 22 added cases exercise scope collisions, duplicate names, explicit alias
evidence, forbidden parent changes, quarantine, retirement, pin tampering,
nonfinite/duplicate-key JSON, deterministic ordering and protected output paths.
The complete geography suite contains 97 tests.

Review the exact source/reference records before introducing any new council,
changing a parent relationship, adding a spelling alias or restoring a missing
feature. Any application correction must preserve valid existing IDs and record
its effect on saved selections and the effective release version. The separate
[UUID crosswalk contract](APP_ADOPTION_AND_UUID_CROSSWALK.md) continues to govern
verified database mappings; these review candidates are not that crosswalk.
