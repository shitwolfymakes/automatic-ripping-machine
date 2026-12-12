# Identify corpus

Each `cases/<name>.json` is one disc: `scan` (a `ScanResult`), `source_name` (the ISO file name, or null), `now`,
`providers` (the file in `providers/` that answers its provider calls), `expected` (the identity a person wrote down:
`decision` `apply`/`hold`/`miss`, `work` `{title, year, kind}` or null, `season`, `disc`, `episode_order` as
`[ref, season, episode]` rows sorted by season and episode, `shortlist` rows sorted by year for a hold, and
`placement_holds`, each placement claim source's hold reasons),
`expected_confidence` (`high`, or `check` while a real-world fact still needs confirming) and `old` (what the
current identify path produces; a comparison column, never a target). A providers file is either
`{"mode": "catalog", "works": [...]}`, a list of movies and shows (titles, akas, years, ids, runtimes, episodes)
served the way TMDb, TVmaze, TVDB and OMDb answer searches and id lookups, or `{"mode": "replay", "responses": {...}}`,
recorded responses keyed `"<service> <METHOD> <path>?<sorted query without API keys>"` and replayed exactly; keys and
tokens are never stored. A request neither mode can answer gets a 404 and is listed as a miss.
A `hold` case meets its `expected` shortlist when the path offers every expected row and its best row is one of
them; further close rows may follow (the path lists rows best first, `expected` lists them by year). Every other field,
and every other decision, must be equal.
`devtools/identify-corpus.py run --path new` prints the expected/old/new table (run from
`services/backend`); `record --job <id> --out <dir>` captures a live job as a replay case with `expected` left empty.
