# Mtaa 2.0 preparation and compatibility

This increment adds offline source auditing and reconciliation tools. The
existing Mtaa 1.4 Python package remains unchanged: `setup.py`, `mtaa/__init__.py`,
`mtaa/tanzania_json.py`, `json_transformer.py`, and the 26 `locations/*.csv` files
retain their original behavior and bytes. No release is published by these
tools.

The new tooling requires Python 3.10 or newer. It is not imported by the existing
package, and it does not change that package's declared Python requirement.

## File layout

| Path | Responsibility |
| --- | --- |
| `scripts/geography/import_mtaa_legacy.py` | Verify and stage a pinned source snapshot with complete provenance and quarantine. |
| `scripts/geography/reconcile_mtaa_reference.py` | Produce review-only name candidates against an externally pinned hierarchy. |
| `scripts/geography/test_*.py` | Standard-library behavioral tests for the offline tools. |
| `data/tanzania/mtaa-legacy-source-manifest.json` | Immutable source commit, all 26 checksums, known discrepancy evidence and license provenance. |
| `data/tanzania/census-2022-reference-exclusions.json` | Evidence-backed candidate exclusions for one external reference checksum. |
| `data/tanzania/legacy-region-review-aliases.json` | One explicit, source/reference-bound Dar region label alias for candidate review only. |
| `data/tanzania/tanzania-authority-source-registry.json` | Official source URLs, inspected versions, hashes, schema findings and reuse evidence. |
| `scripts/geography/validate_uuid_crosswalk.py` | Structural validation of independently pinned, reviewed UUID crosswalk proposals; never activates mappings. |
| `docs/geography/` | Input contracts, audit findings, compatibility, source evidence and app adoption. |

Use a separate checkout at the pinned source commit when running the importer.
The tooling commit will advance as fixes are made; the data-source commit does
not advance merely because tooling changed. A source update requires a new
audited manifest and an explicit comparison with the prior release.

## Identifiers and consumer compatibility

| Identifier | Treatment |
| --- | --- |
| Legacy Mtaa attribute/dictionary access | Unchanged in this increment. |
| `mtaa-legacy-v1:record:*` | Stable source-scoped normalized row identity; not an official geographic code. |
| `mtaa-legacy-v1:postal-ward:*` | Stable review grouping for a complete legacy postal ward path. |
| External `tz2022:*` IDs | Preserved exactly in candidate output; no renumbering or replacement. |
| Makazi `public.locations.id` UUIDs | Not created or reassigned by import or reconciliation. A separate reviewed UUID crosswalk is required. |
| Existing listing-to-location relationships | Untouched; no database mutation is performed. |

Names and postcodes are evidence fields, not substitutes for verified identity.
The source's postal districts must not be coerced into census councils. Source
`STREET` and `PLACES` fields do not establish legal village, mtaa or hamlet types.
No tool infers coordinates or boundaries from a name.

Makazi, Hama and Admin can share a versioned geographic query contract while
retaining those distinctions. Hama destinations that require a latitude and
longitude still require an actual map/geocoding selection. A name-only reference
candidate cannot serve as a verified booking coordinate.

An ordinary unmatched location string may remain a keyword search input in a
consumer application. An explicit exact-scope selection must retain its scope
or report that the scope is unavailable; it must not be silently broadened.

## Promotion prerequisites

The current outputs are marked unverified or pending review and cannot be
activated by these tools. Promotion to a public shared release needs concrete
evidence for each of the following:

1. Applicable source acquisition and redistribution terms, with separate source
   records for TCRA postcodes, NBS administrative data and any other provider.
   A software repository license does not automatically settle the terms of an
   authoritative national address data release.
2. Reconciliation with current authoritative hierarchy, including the five
   Zanzibar regions and properly identified shehia. Report council totals and
   other aggregates must not become place records.
3. Review of the 527 quarantined legacy rows, ambiguous name/code relationships,
   the Arusha differences, and unresolved reference matches. Correction evidence
   must identify the source record and preserve history.
4. A reviewed, version-bound crosswalk that preserves existing reference IDs,
   UUIDs and listing relationships. A single name candidate is insufficient.
5. Certified boundary provenance and compatible terms before boundary-based
   geocoding or exact geographic claims. Large building/road datasets should be
   stored separately from the transactional place dictionary.
6. Consumer contract checks, bounded query behavior, rollback evidence and live
   verification before application activation. There is no production migration
   or release toggle in this offline toolset.

Changes to source files, tools, reference snapshots, exclusions and reviewed
crosswalks must each be traceable to their own version/checksum. The shared data
release and application deployment are separate events; publishing code alone
does not certify or activate the national dataset.

See [authoritative source findings](AUTHORITATIVE_SOURCES.md) for the current
evidence inventory, and [app adoption and UUID crosswalk requirements](APP_ADOPTION_AND_UUID_CROSSWALK.md)
for the consumer boundary and the separate review contract.
