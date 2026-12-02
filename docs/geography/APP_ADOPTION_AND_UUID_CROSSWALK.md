# App adoption and the existing-location UUID crosswalk

## Delivery boundary

This change provides an offline, dependency-free review validator for a proposed
crosswalk from existing Makazi `public.locations.id` UUIDs to the versioned
Tanzania reference. It also records the actual Hama and Admin integration points.
It does not install a database table, replace a foreign key, publish a mapping,
change a feature flag, or enable exact geographic search.

The source importer and the administrative-name candidate generator are separate
steps. Their unreviewed records are not accepted as a UUID crosswalk. A name match,
including a unique name match, is not a reviewed location assignment.

## Application integration boundaries

Application source/deployment receipts remain with their private repositories.
This public contract contains no production project reference, deployment ID,
customer record, reviewer identity, private snapshot or credential. Refresh each
application's actual source and ownership before wiring an adapter.

| Surface | Existing contract to preserve | Consequence for shared geography |
| --- | --- | --- |
| Makazi dictionary | Versioned names, IDs and parent labels; `hasCoordinates: false`. The browser helper consumes a small response, and ordinary no-result corrections are explicit keyword actions. | Keep this name-reference contract separate from membership, property position and address verification. |
| Makazi exact search | Reviewed route and listing assignments are separate from the name dictionary. | Do not make production admission depend on a crosswalk JSON status or a successful name lookup. |
| Hama location picker | `location-input.tsx` selects a curated `Area` with approximate coordinates or an explicit customer map pin. `PickedPlace` requires latitude/longitude. | A coordinate-free dictionary result cannot be passed to `onPick` or substituted for a confirmed moving destination. |
| Hama mover directory | `movers/page.tsx` uses a private move intent when available. Unknown public `from`/`to` text becomes an ordinary directory keyword. Coverage matching uses declared area/city names. | Preserve unmatched-text behavior. Canonical coverage needs its own reviewed mapping; an administrative name cannot claim mover availability or route acceptance. |
| Hama region and popular places | `region.ts` stores an `AREA_GROUPS` label; the groups mix cities and regions. `popular-places.tsx` joins activity to `AREAS` by display name. | These values are not canonical administrative IDs. Do not infer a region/council crosswalk, reuse approximate centres as boundaries, or join new same-named wards by text. |
| MakaziAdmin listings | Authenticated rent moderation and title/address text search remain separate from a canonical geography review view. | Keep existing moderation, authorization, counts, filters and search behavior intact. |

## UUID crosswalk v1

`scripts/geography/validate_uuid_crosswalk.py` checks three files against three
independently supplied SHA-256 pins. The caller separately supplies the intended
project reference and a UTC review time. Pins must be obtained through the
authorized source/review process; copying a digest asserted inside an untrusted
document does not establish provenance.

The first version supports only Makazi `public.locations`. Hama's curated
`Area[]` entries have no UUID registry and are deliberately not coerced into this
contract. Listing UUID assignments, Hama moving jobs, customer map pins and route
aliases remain separate entities with separate authorization and invalidation.

### Source snapshot

```json
{
  "contract": "mtaa-locations-source-snapshot-v1",
  "source": {
    "system": "makazi",
    "projectRef": "abcdefghijklmnopqrst",
    "relation": "public.locations"
  },
  "capturedAt": "2026-12-02T11:00:00Z",
  "rows": [
    {
      "id": "10000000-0000-4000-8000-000000000001",
      "revisionSha256": "REPLACE_WITH_REVIEWED_ROW_FINGERPRINT"
    }
  ]
}
```

The project reference and UUID above are synthetic examples. A snapshot contains
only the supplied source rows, so the report makes no claim that it covers all
production locations or all Tanzania. Export completeness must be established by
the database owner using the actual query/count or transaction snapshot receipt.

Generate each `revisionSha256` with `location_fingerprint(row)` over these exact
fields, including explicit nulls:

```text
id, name, region, district, ward, latitude, longitude
```

The fingerprint hashes the UTF-8 compact JSON array of those values in that order.
It does not normalize spelling, case, whitespace, administrative labels or
coordinates. Use this same function on the review export and the fresh validation
export; numeric representation is part of its v1 serialization. The helper
rejects missing/extra fields, booleans or non-finite values in coordinate fields,
and coordinates outside normal numeric latitude/longitude ranges. This is numeric
validation only, not proof that a point belongs to Tanzania or to a jurisdiction.

The authorized exporter computes fingerprints from a current database read. It
must not copy the old crosswalk's fingerprint into a new source snapshot. Before
any future persistent activation, re-read the actual source row and compare its
fingerprint transactionally so an intervening edit cannot retain stale review.
The offline script itself neither reads production nor proves that an export is
fresh or genuine.

### Proposed crosswalk

```json
{
  "contract": "mtaa-locations-uuid-crosswalk-v1",
  "source": {
    "system": "makazi",
    "projectRef": "abcdefghijklmnopqrst",
    "relation": "public.locations",
    "snapshotSha256": "REPLACE_WITH_INDEPENDENT_SOURCE_FILE_SHA256"
  },
  "catalog": {
    "version": "REPLACE_WITH_PINNED_CATALOG_VERSION",
    "sha256": "REPLACE_WITH_INDEPENDENT_CATALOG_FILE_SHA256"
  },
  "entries": [
    {
      "sourceId": "10000000-0000-4000-8000-000000000001",
      "sourceRevisionSha256": "REPLACE_WITH_REVIEWED_ROW_FINGERPRINT",
      "catalogPlaceId": null,
      "catalogPath": [],
      "relationship": null,
      "review": {
        "status": "pending",
        "evidenceRef": null,
        "reviewerId": null,
        "reviewedAt": null
      }
    }
  ]
}
```

This example deliberately contains no asserted real mapping. To record a proposed
reviewed target, use its exact catalog ID and complete root-to-target path,
including the target itself. For a ward/shehia, that means region, council and
ward/shehia IDs. A council path has region and council; a region path has only the
region. IDs are read from the pinned reference, never regenerated from names.

`relationship` is `same_place` or `within`. The distinction is mandatory: a
neighborhood within a ward is not an assertion that the neighborhood and ward are
the same administrative unit. The validator checks that the relationship is
explicit; the review evidence must substantiate its meaning.

Each source UUID occurs at most once, including pending or rejected entries.
Unknown source UUIDs, duplicate source rows or competing mappings fail validation.
Different source UUIDs may reference the same administrative unit if independently
reviewed; this does not merge or replace the UUIDs.

Review statuses use the existing Makazi vocabulary: `pending`, `verified`, and
`rejected`. Both reviewed outcomes require a nonempty evidence reference, reviewer
UUID and valid non-future UTC timestamp. Pending entries contain no reviewer
assertion. A `verified` entry must have a target. A missing or ambiguous match
stays pending with a null target; it is never broadened to its parent.

The validator checks that a reviewed row is structurally complete. It cannot
authenticate a reviewer or inspect the evidence. That requires the authorized
server review flow and audit log. A client-supplied status cannot confer trust.

### Pinned catalog

The reference file uses the existing Makazi census JSON shape: `metadata` with
`country` and `version`, plus `regions`, `councils`, and `wards`. IDs must be unique;
councils must reference regions; wards/shehia must reference councils. The
crosswalk's path must equal the path assembled from those explicit parent edges.
The script never infers a postal district-to-council relationship.

The current 2022 reference remains provisional and coordinate-free. Successful
structural validation does not settle source licensing, current administrative
amendments, missing units, official codes, certified boundaries or listing
membership. A separate reviewed catalog release supplies those assurances where
they are actually established.

In particular, consult the [reference exclusions](../../data/tanzania/census-2022-reference-exclusions.json)
before reviewing targets. That register identifies three aggregate rows that the
baseline reference misclassifies as shehia:

- `tz2022:s:mjini-magharibi/mjini-municipal-council/mjini`
- `tz2022:s:mjini-magharibi/mjini-municipal-council/magharibi-a`
- `tz2022:s:mjini-magharibi/mjini-municipal-council/magharibi-b`

The candidate generator excludes those IDs. The structural UUID validator does
not authenticate a reference or apply the candidate generator's exclusions, so a
structural pass cannot override that evidence register or approve one of those
targets. Resolve known reference defects through the reviewed catalog release
before any production crosswalk can use it. This keeps historical snapshot IDs
intact without treating a well-formed but incorrect hierarchy as authoritative.

### Run and report

Supply pins from the source/review receipt; the placeholders below are not values
to copy into a release:

```sh
python scripts/geography/validate_uuid_crosswalk.py \
  --source source-snapshot.json --source-sha256 "$MTAA_SOURCE_SHA256" \
  --catalog census-2022.json --catalog-sha256 "$MTAA_CATALOG_SHA256" \
  --crosswalk proposed-crosswalk.json --crosswalk-sha256 "$MTAA_CROSSWALK_SHA256" \
  --project-ref "$MTAA_PROJECT_REF" --as-of "$MTAA_REVIEW_TIME_UTC" \
  --report crosswalk-review-report.json
```

Each input is bounded to 32 MiB and 100,000 rows; duplicate JSON keys and non-finite
JSON constants are rejected. Input validation finishes before a report is created.
The report path is created exclusively and an existing report is never overwritten.

A passing report has `status: structurally_valid_for_review`, counts pending,
declared verified and rejected entries, and separately counts supplied source rows
without entries. It includes input hashes, catalog version and source binding, but
no row UUIDs, reviewer IDs, evidence references, place mappings or coordinates.
`activationAllowed` and `reviewEvidenceAuthenticated` are always false. Exit 0
means the supplied documents satisfy the structural contract; it does not mean
the mapping is approved, complete or installed in an application.

## Concrete app adapters to implement next

### Hama: name reference before position selection

Add a small versioned client or same-origin server adapter for the shared public
dictionary. Use a fixed approved origin, allowlisted parameters, bounded reads,
timeouts and cancellation; do not issue an external geocoder request per keystroke
or copy the full census into Hama's client bundle. Include disambiguating parent
labels and preserve an explicit selection event.

A selected name produces a separate draft shape containing catalog version, ID,
label and parents. It has no `lat`/`lng`, cannot satisfy `PickedPlace`, and cannot
make `routeReady` true. The customer still chooses a supported existing place or
an explicit map position through the current booking flow. Do not assign the
nearest curated town's coordinates to a dictionary name. A customer's precise pin
is private route input, not evidence that an administrative boundary is correct.

For mover-directory text search, unrecognized input remains an ordinary keyword.
An explicitly selected canonical scope needs a server-enforced, reviewed mover
coverage mapping. If that exact scope cannot be served, preserve the selection and
show unavailable; never turn it into an unscoped or neighboring-area result set.
Changing it to a keyword search requires another explicit customer action.

### Admin: review observations before assignment writes

An initial authenticated, read-only panel can consume the review report's counts,
version, hashes and unavailable state. It should distinguish missing evidence from
zero unresolved rows. Use the existing Admin authorization machinery before
creating privileged clients; do not expose reviewer/evidence/source-record detail
through the public name API. Admin UI is English-only under its existing rules.

The later record-review workflow must bind each operation to the exact source UUID,
expected current fingerprint and catalog version/path, authenticate the reviewer,
retain evidence and audit time, and detect conflicting changes transactionally.
The server supplies project binding and actor identity. The client cannot choose
the source project or self-attest a `verified` status. Preserve listing moderation
and the existing staging-only exact-geography switch while this is developed.

A verified `locations` reference link does not automatically verify every listing
that references it. Existing listing assignments additionally depend on the
listing's address, position, ownership and related property/unit state; Makazi's
staged design invalidates those assignments when those fields change. Keep that
separate assignment and invalidation contract.

## Verification scope

The synthetic suite exercises same-named wards with different parents, ward and
shehia paths, missing/unknown IDs, pending and partial review, competing entries,
wrong project/relation, stale catalog content/version, changed source fields,
review evidence/time shape, forbidden coordinates/activation fields, JSON/hash
validation and the actual CLI's no-overwrite/failure behavior.

```sh
python -m unittest discover -s scripts/geography -p 'test_validate_uuid_crosswalk.py' -v
```

Run this with the importer/reconciler suites in the disposable cloud test
environment. It provides no production UUID coverage evidence, database migration
acceptance, Hama booking/browser acceptance or Admin authorization acceptance.
Those belong to the corresponding app integration and reviewed data release.
