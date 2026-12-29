#!/usr/bin/env bash
# services/_common/test-entrypoint-makemkv.sh
# Zero-infra unit test for seed_makemkv_sdf / prepare_makemkv_dir. Sources the
# entrypoint via its ARM_ENTRYPOINT_SOURCE_ONLY seam and shadows chown with a
# recorder, so it runs unprivileged.
# shellcheck disable=SC2317,SC2329  # shadow functions are invoked indirectly
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARM_ENTRYPOINT_SOURCE_ONLY=1
export ARM_ENTRYPOINT_SOURCE_ONLY
# shellcheck disable=SC1091
source "${HERE}/docker-entrypoint.sh"

fail() { echo "FAIL: $*" >&2; exit 1; }

CHOWN_LOG=()
chown() { CHOWN_LOG+=("$*"); }

tmp="$(mktemp -d)"
trap 'rm -rf "${tmp}"' EXIT
seed="${tmp}/seed"
home="${tmp}/home/arm"
vol="${home}/.MakeMKV"
mkdir -p "${seed}"
printf 'seed-sdf' >"${seed}/sdf.bin"
touch -d '2026-01-02' "${seed}/.sdf_refreshed"

# --- no seed baked (non-ripper image or failed bake): nothing happens ---
seed_makemkv_sdf "${tmp}/absent" "${vol}"
[[ ! -e "${vol}" ]] || fail "absent seed must not create the volume dir"

# --- case 1: empty volume is seeded, sentinel mtime copied ---
mkdir -p "${vol}"
seed_makemkv_sdf "${seed}" "${vol}"
[[ "$(<"${vol}/sdf.bin")" == "seed-sdf" ]] || fail "empty volume not seeded"
[[ "${vol}/.sdf_refreshed" -nt "${seed}/.sdf_refreshed" ]] && fail "sentinel mtime not copied"
[[ "${seed}/.sdf_refreshed" -nt "${vol}/.sdf_refreshed" ]] && fail "sentinel mtime not copied"

# --- case 2: a fresher volume (runtime refresh) is kept ---
printf 'fresh-sdf' >"${vol}/sdf.bin"
touch -d '2026-06-01' "${vol}/.sdf_refreshed"
seed_makemkv_sdf "${seed}" "${vol}"
[[ "$(<"${vol}/sdf.bin")" == "fresh-sdf" ]] || fail "fresher volume was overwritten"

# --- case 3: a newer seed (new image) replaces an older volume copy ---
touch -d '2026-12-01' "${seed}/.sdf_refreshed"
printf 'new-seed' >"${seed}/sdf.bin"
seed_makemkv_sdf "${seed}" "${vol}"
[[ "$(<"${vol}/sdf.bin")" == "new-seed" ]] || fail "newer seed not applied"

# --- case 4: sentinel missing re-seeds even over an existing sdf.bin ---
rm -f "${vol}/.sdf_refreshed"
printf 'stale' >"${vol}/sdf.bin"
seed_makemkv_sdf "${seed}" "${vol}"
[[ "$(<"${vol}/sdf.bin")" == "new-seed" ]] || fail "missing sentinel must re-seed"

# --- case 5: the seed replaces sdf.bin atomically (a reader holding the old
# file keeps its content) and leaves it readable ---
ln "${vol}/sdf.bin" "${tmp}/held"
touch -d '2027-01-01' "${seed}/.sdf_refreshed"
printf 'newer-seed' >"${seed}/sdf.bin"
seed_makemkv_sdf "${seed}" "${vol}"
[[ "$(<"${vol}/sdf.bin")" == "newer-seed" ]] || fail "newer seed not applied atomically"
[[ "$(<"${tmp}/held")" == "new-seed" ]] || fail "sdf.bin rewritten in place"
[[ "$(stat -c %a "${vol}/sdf.bin")" == "644" ]] || fail "seeded sdf.bin not 0644"
compgen -G "${vol}/*.??????" >/dev/null && fail "temp file left behind"
compgen -G "${vol}/.sdf_refreshed.??????" >/dev/null && fail "sentinel temp file left behind"

# --- case 6: planted symlinks are replaced, never followed ---
printf 'victim' >"${tmp}/victim"
touch -d '2020-01-01' "${tmp}/victim-sentinel"
rm "${vol}/sdf.bin" "${vol}/.sdf_refreshed"
ln -s "${tmp}/victim" "${vol}/sdf.bin"
ln -s "${tmp}/victim-sentinel" "${vol}/.sdf_refreshed"
seed_makemkv_sdf "${seed}" "${vol}"
[[ "$(<"${tmp}/victim")" == "victim" ]] || fail "seed wrote through an sdf.bin symlink"
[[ -L "${vol}/sdf.bin" || -L "${vol}/.sdf_refreshed" ]] && fail "symlink not replaced"
[[ "$(<"${vol}/sdf.bin")" == "newer-seed" ]] || fail "symlinked sdf.bin not reseeded"
[[ "${tmp}/victim-sentinel" -nt "${tmp}/held" ]] && fail "seed touched through a sentinel symlink"

# --- case 7: a volume root cannot write (NFS root_squash) warns instead of
# aborting the entrypoint, which runs under set -e, and leaves no temp file.
# Run in a fresh shell so set -e applies as it does in the real entrypoint. ---
seed_under_set_e() {  # <shadow function definitions>
    bash -c 'set -euo pipefail
        ARM_ENTRYPOINT_SOURCE_ONLY=1 source "$1"
        eval "$2"
        seed_makemkv_sdf "$3" "$4"
        echo seeded-or-skipped' _ "${HERE}/docker-entrypoint.sh" "$1" "${seed}" "${vol}" 2>&1
}
rm -f "${vol}/.sdf_refreshed"
printf 'kept' >"${vol}/sdf.bin"
out="$(seed_under_set_e 'mktemp() { return 1; }')" || fail "unwritable volume aborted the entrypoint: ${out}"
[[ "${out}" == *WARN* && "${out}" == *seeded-or-skipped ]] || fail "unwritable volume not reported: ${out}"
[[ "$(<"${vol}/sdf.bin")" == "kept" ]] || fail "failed seed changed sdf.bin"
out="$(seed_under_set_e 'mv() { return 1; }')" || fail "failed rename aborted the entrypoint: ${out}"
[[ "${out}" == *WARN* ]] || fail "failed rename not reported: ${out}"
compgen -G "${vol}/sdf.bin.??????" >/dev/null && fail "failed seed left its temp file"

# --- prepare_makemkv_dir: creates, seeds-independent, chowns recursively ---
rm -rf "${home}"
mkdir -p "${home}"
CHOWN_LOG=()
prepare_makemkv_dir "${vol}"
[[ -d "${vol}" ]] || fail "dir not created"
[[ "${CHOWN_LOG[0]}" == "arm:arm ${home}" ]] || fail "home chown: ${CHOWN_LOG[0]}"
[[ "${CHOWN_LOG[1]}" == "-R arm:arm ${vol}" ]] || fail "recursive chown: ${CHOWN_LOG[1]}"

# --- prepare_makemkv_dir: a failing chown (NFS root_squash, unmapped uid)
# warns instead of aborting the entrypoint ---
chown() { return 1; }
err="$(prepare_makemkv_dir "${vol}" 2>&1)" || fail "chown failure aborted prepare_makemkv_dir"
[[ "${err}" == *WARN* ]] || fail "chown failure not reported: ${err}"

echo "test-entrypoint-makemkv: OK"
