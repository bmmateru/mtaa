# Shared Mtaa reference service

The shared manifest at `data/tanzania/shared-release.json` describes immutable
postal-reference bytes and the current application API contracts. The existing
Python package API and version are unchanged.

## Published reference

The first postal release has **3,875 postal ward-name scopes across 26 mainland
regions**, derived from the previously audited Mtaa source commit
`dbaa4b932be2573fc14817e2f9086cb5e9ee3a08`. It excludes 527 quarantined records.
Its fields retain the source CSV path and source line. The compact output is
890,338 bytes with SHA-256
`8073992a8f623ba6147085b407f30f8ed674aff9e0d68ee5d64a25f7613618d7`.

The source's **postal district** is retained as a postal district. No census
council, geographic UUID, property coordinate, exact administrative membership,
current official postcode, or verified listing address is inferred. Zanzibar
is absent from this legacy postal source; administrative name lookup separately
includes the corrected 31-region reference. Search UI must preserve these
different scopes and show explicit selections with parent names.

Project-owner source use is approved in
`data/tanzania/source-use-approval-2026-12-02.json`. Existing source attribution,
upstream terms, original CSVs, quarantine and NBS reconciliation reports remain
unchanged. This publication is a legacy name reference and does not resolve the
unreviewed NBS parent/name discrepancies.

## Reproduce the exact reference

Run the pinned legacy importer as described in `MTAA_LEGACY_IMPORT.md`, then:

```sh
python scripts/geography/build_postal_reference.py \
  --staging /absolute/path/to/pinned-staging \
  --output /absolute/path/to/new-postal-directory.json
```

The exporter independently pins the raw staging manifest, verifies and parses
the same staged bytes, preserves the first checksum-pinned representative for
each postal path, checks the coverage and final output hash, and uses exclusive
file creation. It performs no network or database operation. A future source
release requires reviewed new pins and an explicit version; do not change the
v1 identifier normalization or retarget existing IDs.

## Service contracts

| Service | Purpose | Identity and limitations |
|---|---|---|
| `https://makazi.io/api/geo/tanzania?v=1` | Region/council/ward/shehia lookup and parent-qualified autocomplete | Existing `tz2022:*` IDs and corrected `2022-PHC-derived-v0.2` snapshot; no coordinates. Optional `match=near` requires an explicit customer choice. |
| `https://makazi.io/api/geo/discovery?q=14111&limit=6` | Postal-name and landmark discovery | Bounded reference results. Postal names lead to a literal area-name search; a source-backed landmark reference point may lead to a radius search. Neither verifies a property pin. |

Consumers retain their account authorization and booking/listing requirements.
Reference APIs do not convey permission to read private inventory or assign an
address. No source dataset is bundled into browser autocomplete.

## Scheduled source updates

Makazi's authenticated `GET /api/cron/mtaa-source-refresh` runs weekly at 04:00
UTC on Sunday when `geo_source_updates` is enabled. It resolves this repository's
current `main` commit, fetches the manifest and postal payload from that same
immutable commit, bounds all requests, validates record types and counts, and
verifies the exact SHA-256. It separately observes the pinned legacy upstream,
NBS ward archive, and TCRA 2026 postcode-plan document for drift.

Changed public references are **staged for review**. Only bytes matching an
already reviewed database payload can become active. Observing a new upstream
commit or archive hash does not automatically assign geographic IDs, move
parents, change listing mappings, infer GPS, or replace active data. Upstream
failures retain the last approved release and are recorded separately from an
unchanged source. `mtaa_source_update_status()` exposes the latest internal
observations and pending-release count to the service role.

The manifest identifies supported endpoints; deployment and live activation are
recorded in the Makazi production release receipt. A Git merge alone is not
evidence that the application service or scheduled task is active.
