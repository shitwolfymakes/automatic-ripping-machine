# devtools

Scripts that support local development of the ARM stack. Not shipped to end users.

## setup-dev.sh

One-shot dev-environment bootstrap. Run once after cloning:

```bash
bash devtools/setup-dev.sh
```

What it does (idempotent — safe to re-run):

1. Checks that `uv`, `docker`, `docker compose`, and `openssl` are available.
2. Runs `uv sync` to create `.venv/` with all workspace members.
3. Generates the CA and leaf certificates under `arm/certs/` if `arm/certs/arm-ca.crt` isn't already present.
4. Creates `.env` from `.env.example` if missing, filling in a random `POSTGRES_PASSWORD` and `ARM_SERVICE_TOKEN`, and detecting `PUID`/`PGID`/`CDROM_GID` from the host. An existing `.env` is left untouched.
5. Creates `docker-compose.yml` from the template — no drive enumeration; enroll drives from the UI.
6. Writes a host-wide udev rule (`KERNEL=="sr[0-9]*"`, `UDISKS_AUTO=0`).

`bash devtools/setup-dev.sh up` runs the same setup and then builds and starts the stack.

Certificates come from `deploy/lib/certs.sh`, the same code the production installer uses. `setup-dev.sh` and `deploy/armctl.sh` share `deploy/lib/`: host detection, the udev rule and the lifecycle safety steps have one definition. See [../docs/developers/architecture/05-cross-cutting.md § Transport (TLS)](../docs/developers/architecture/05-cross-cutting.md#transport-tls) for the full cert design.

## install-drill.sh

End-to-end drill of the production installer against images built from this checkout. Manual, not in CI.

```bash
bash devtools/install-drill.sh
```

It installs into a throwaway folder with the ripper-only profile, starts the stack, checks the backend's health, runs `armctl down`, and removes what it created. No host changes are made (`--no-host-changes`).

Run it on a host that has no ARM v3 stack: the stack's container names and its data volume are fixed (`armv3-*`, `armv3_arm-data`), so a drill beside a dev stack or a real install would collide with it. The script refuses if it finds either.

## ripper-containers.sh

Manages the `arm-ripper-<serial>` containers the backend creates for enrolled drives — they live outside the compose project, so `docker compose down` leaves them running.

```bash
bash devtools/ripper-containers.sh {list|stop|remove}
```

`list` shows name/drive id/image/state; `stop` stops them (the backend restarts them on next boot or `docker start`); `remove` stops and removes them (the backend recreates enrolled ones at next boot).

## iso-smoke.sh

Fixture-driven Phase 15 smoke — runs the ripper end-to-end against the matrix256-corpus Sintel ISO instead of a physical disc.

```bash
bash devtools/iso-smoke.sh
```

Prereqs: dev stack up (`bash devtools/setup-dev.sh up`) with `ARM_HOST_ISO_LIBRARY_PATH` set in `.env`. No drive is needed: the script stages the ISO into the ISO library and starts the rip through `POST /api/iso/rips`, so the backend spawns and retires its own one-shot ripper. Enrolled drives are not touched.

Defaults to caching the ISO under `~/arm-corpus/` (override with `ISO_CACHE_DIR`). MakeMKV key resolution: `MAKEMKV_KEY` env first (any value MakeMKV accepts — purchased perma-key or a beta you grabbed manually), then a single forum-scrape attempt. See [../docs/developers/contributing/real-disc-smoke.md § Run the test (ISO fixture)](../docs/developers/contributing/real-disc-smoke.md#run-the-test-iso-fixture--no-physical-disc-needed) for the full runbook and known gotchas.

## crash-drill.sh

Phase 9 + 15 backend crash-recovery drill. Injects a synthetic in-flight job into the DB, force-kills the backend, brings it back, and asserts the lifespan-startup sweep recovered the job. Destructive — confirms before touching anything; `--yes` skips the prompt.

## seed-test-data.sh

Populates the running dev DB with a fixture so every screen shows real data instead
of the empty state:

- **Jobs:** 34, in every job status and disc type: movies, a Firefly TV set across the
  Match Episodes states (matched, a guess, no match, show unknown), music CDs, a data
  disc, a disc backup, an ISO rip, and one failure per scan failure reason.
- **Tracks:** every status, role and Blu-ray title class, with staging copies in every state.
- **Transcodes:** every task status and job rollup, plus parked sessions.
- **The rest:** 9 drives over the lifecycle and media states, a disabled GPU, notification
  channels with inbox and delivery rows, per-job logs, and sparse sample files under media.

`seed-ui-extras.py` holds the part that uses the app's own models; the shell script runs
it inside `arm-backend`. The rows are shaped so the live backend leaves them alone. Run
`--clean` before restarting the backend and seed again afterwards: at startup it starts a
ripper for every enrolled drive, the seed ones included, and runs its recovery sweeps. While
seeded, the two running transcodes count against the Settings concurrency limits, so
clean before testing real transcodes.

The failure sentences, extras templates and ISO-name claims are read from the running backend, so
they cannot drift from its code.

```bash
bash devtools/seed-test-data.sh            # clean-then-seed (idempotent; safe to re-run)
bash devtools/seed-test-data.sh --clean    # remove the seed rows, logs and files, and exit
```

Requires the dev stack running (`bash devtools/setup-dev.sh up` — needs `arm-db` for the
inserts and `arm-backend` to mint valid ULID ids). Seed jobs are tagged
`metadata_json {"seed":true}` (drives and channels by name); `--clean` and
re-runs key off those, so it never touches real jobs. Dev-only — not invoked by
`setup-dev.sh` or CI. View the result in the UI at `https://localhost:8081`
(default login `admin` / `admin`).

## trust-ca.sh

Trusts the ARM v3 local CA (`arm/certs/arm-ca.crt`) on your dev machine so
`https://localhost:8081` loads without the self-signed-cert warning and
`curl`/`wget` stop needing `-k`.

```bash
bash devtools/trust-ca.sh            # trust (idempotent / rotation-safe; re-run freely)
bash devtools/trust-ca.sh --untrust  # remove the CA from the trust store(s)
```

Installs into the Linux trust store (`update-ca-certificates`, needs `sudo`) and —
when running under WSL — the **Windows CurrentUser Root** store (`certutil.exe`, no
UAC) so Chrome/Edge on Windows trust it too. Idempotent (remove-then-add), so it's
safe to re-run after `armctl install --rotate-ca`. Dev-only — not run by `setup-dev.sh`
or CI. `deploy/lib/certs.sh` owns CA *generation*; this only *trusts* an existing CA. See
[../docs/developers/architecture/05-cross-cutting.md § Transport (TLS)](../docs/developers/architecture/05-cross-cutting.md#transport-tls).

## regen-openapi-snapshot.sh

Regenerates `services/ui-neu/openapi.snapshot.json` from the live FastAPI app, then reruns `services/ui-neu/scripts/codegen.sh` (when the UI's `node_modules` is installed) so `api.gen.ts` follows. The CI `openapi-drift` job points at this script in its failure message.
