# Vantage Companion 1.44.152 — Gear Search recovery

Gear Search can now start from a small, bundled P99 equipment snapshot if no
usable local index exists. Vantage still requires the publisher's matching
SHA-256 for live P99 Gear Planner updates and preserves the prior index if an
update fails verification or cannot be parsed. The bundled snapshot is
separately attributed and pinned by Vantage; it is not described as a
publisher-verified download. PigParse prices and the Funcamp Wiki are unchanged.

The bundled fallback is data only. It contains the existing Gear Search
field subset (12,122 item/effect rows) normalized to JSON from the public
P99 Gear Planner index retrieved 2026-12-03, whose public metadata credits a
Project 1999 Wiki snapshot dated 2023-03-21. The source SQLite was checked
read-only with trusted schema disabled and passed SQLite integrity validation.
No SQLite schema, runnable content, articles, or images are included. The
fallback does not modify the user's live-download cache.

Live issue: the source served a database whose decompressed SHA-256 was
68e833fecf6458e4427e33f9e766ffd96a920ff22efc9d4d43bb9cba7598489d,
while its independently served metadata declared
ebd27df9aa29c41b0780e46a53a819433af093dae77a60459dadae6dc8372c3d.
This mismatch remains a hard failure for live updates.
