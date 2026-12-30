#!/usr/bin/env bash
# shellcheck disable=SC2317,SC2329,SC2034
# The production stack contract: the committed compose template layered with
# the release overlay and a host overlay. Text checks always run; the
# `docker compose config` checks run when docker is present.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY="${HERE}/.."
ROOT="${DEPLOY}/.."
TEMPLATE="${ROOT}/docker-compose.yml.example"
OVERLAY="${DEPLOY}/docker-compose.release.yml"

fail=0
check() {  # check <label> <expected> <actual>
    local label="$1" want="$2" got="$3"
    if [[ "$want" == "$got" ]]; then
        echo "ok   - ${label}"
    else
        echo "FAIL - ${label}: expected '${want}', got '${got}'" >&2
        fail=1
    fi
}
# backend_env <name>: the backend's resolved environment value. Read from the
# JSON form because the YAML form folds a long value with a space onto the
# next line.
backend_env() {
    compose config --format json | python3 -I -c '
import json, sys
print(json.load(sys.stdin)["services"]["arm-backend"]["environment"].get(sys.argv[1], ""))
' "$1"
}
# image_of <service> <compose yaml>: the service's image, or nothing.
image_of() {
    awk -v s="  $1:" '$0 == s {f=1; next} f && /^  [a-z]/ {exit} f && /^    image:/ {sub(/^    image: */, ""); print; exit}' <<<"$2"
}

# --- text: every service the template only builds gets a release image -----------
# This is the one thing a new built-from-source service needs: a line in the
# release overlay. Everything else in the template reaches production as is.
built_only="$(awk '
    /^  [a-z][a-z0-9-]*:$/ { svc=$1; sub(":", "", svc); order[++n]=svc; next }
    /^    image:/ { img[svc]=1 }
    /^    build:/ { bld[svc]=1 }
    END { for (i = 1; i <= n; i++) if (bld[order[i]] && !img[order[i]]) print order[i] }
' "${TEMPLATE}")"
check "the template's build-only services are the three we expect" \
    "arm-backend arm-data-init arm-ui" "$(tr '\n' ' ' <<<"${built_only}" | sed 's/ $//')"
overlay_text="$(cat "${OVERLAY}")"
while IFS= read -r svc; do
    [[ -n "${svc}" ]] || continue
    got="$(image_of "${svc}" "${overlay_text}")"
    # shellcheck disable=SC2016  # the literal ${...} text is what we look for
    check "release overlay names an image for ${svc}" "yes" "$( [[ "${got}" == *'${ARM_IMAGE_PREFIX'*'${ARM_IMAGE_TAG'* ]] && echo yes || echo no )"
done <<<"${built_only}"

if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
    echo "skip - docker compose not available; contract checked by text only"
    exit "$fail"
fi

# --- docker compose config: the layered stack as armctl runs it -------------------
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
archive="$(bash "${DEPLOY}/build-bundle.sh" v3.9.9 "${TMP}/out")"
ARM_DIR="${TMP}/home/arm"
REL="${ARM_DIR}/.armctl/releases/v3.9.9"
mkdir -p "${REL}"; tar -xzf "${archive}" -C "${REL}"

export ARMCTL_SOURCE_ONLY=1
# shellcheck disable=SC1091
source "${REL}/armctl.sh"
armctl_settings

# A storage folder with a space in its name.
PROFILE=full; RIPPER_ONLY=0
RAW_PATH="${TMP}/My Passport/rips"; MEDIA_PATH="${TMP}/nas/media"
mkdir -p "${RAW_PATH}" "${MEDIA_PATH}"
ARM_IMAGE_TAG_DEFAULT="v3.9.9"; IMAGE_PREFIX_ARG=""
detect_gpus() { printf '[]'; }
detect_render_gid() { :; }
write_env >/dev/null
write_host_overlay

rc=0; cfg="$(compose config 2>"${TMP}/config.err")" || rc=$?
check "layered config is valid" "0" "$rc"
if [[ "$rc" -ne 0 ]]; then cat "${TMP}/config.err" >&2; exit 1; fi

check "project name is armv3" "armv3" "$(sed -n 's/^name: //p' <<<"${cfg}" | head -n 1)"
while IFS= read -r svc; do
    img="$(image_of "${svc}" "${cfg}")"
    case "${img}" in
        postgres:*|docker.io/automaticrippingmachine/arm-*:v3.9.9|docker.io/automaticrippingmachine/arm-*:v3.9.9-intel|docker.io/automaticrippingmachine/arm-*:v3.9.9-amd)
            check "${svc} runs a release image" "yes" "yes" ;;
        *)  check "${svc} runs a release image" "a registry image at v3.9.9" "${img:-none}" ;;
    esac
done < <(compose config --services)

# Mounts: the backend's /raw and /media come from the chosen folders, and
# every other host path is inside the arm folder or a system path the template
# names on purpose.
mounts="$(awk '
    /^  [a-z][a-z0-9-]*:$/ { svc=$1; sub(":", "", svc) }
    /^ *source: / { src=$0; sub(/^ *source: /, "", src) }
    /^ *target: / { if (src != "") { t=$0; sub(/^ *target: /, "", t); print svc "|" src "|" t; src="" } }
' <<<"${cfg}")"
check "backend /raw is the chosen folder, spaces and all" "arm-backend|${RAW_PATH}|/raw" "$(grep '^arm-backend|.*|/raw$' <<<"${mounts}")"
check "backend /media is the chosen folder" "arm-backend|${MEDIA_PATH}|/media" "$(grep '^arm-backend|.*|/media$' <<<"${mounts}")"
check "backend mounts no /staging while staging is unset" "" \
    "$(grep '^arm-backend|.*|/staging$' <<<"${mounts}")"
stray=""
while IFS='|' read -r svc src target; do
    case "${src}" in
        "${ARM_DIR}"/*|"${RAW_PATH}"|"${RAW_PATH}"/*|"${MEDIA_PATH}"|/var/run/docker.sock|/dev/disk) ;;
        /*) stray+="${svc}:${src} " ;;
        *)  ;;   # a named volume
    esac
done <<<"${mounts}"
check "no host path escapes the arm folder" "" "${stray}"

# The rippers' MakeMKV volume is created by the backend's docker calls, not a
# compose service, so compose owns it (creates it, removes it on
# `down --volumes`) only while the template declares and mounts it: config
# drops a declared volume that no service mounts.
makemkv_volume="$(sed -n 's/^MAKEMKV_VOLUME = "\(.*\)"$/\1/p' "${ROOT}/services/backend/arm_backend/ripper_container_spec.py")"
compose_volumes="$(awk '/^volumes:$/ {f=1; next} f && /^[a-z]/ {exit} f && /^    name: / {sub(/^    name: /, ""); print}' <<<"${cfg}")"
check "compose owns the rippers' MakeMKV volume" "${makemkv_volume:-MAKEMKV_VOLUME not found}" "$(grep -x -- "${makemkv_volume:-none}" <<<"${compose_volumes}" || true)"

check "backend is told the raw folder for spawned containers" "${RAW_PATH}" "$(backend_env ARM_HOST_RAW_PATH)"

# A staging folder on shared storage is mounted at /staging and told to the backend.
STAGING_PATH="${TMP}/nas/staging"; mkdir -p "${STAGING_PATH}"
write_env >/dev/null
write_host_overlay
cfg="$(compose config)"
mounts_staged="$(awk '
    /^  [a-z][a-z0-9-]*:$/ { svc=$1; sub(":", "", svc) }
    /^ *source: / { src=$0; sub(/^ *source: /, "", src) }
    /^ *target: / { if (src != "") { t=$0; sub(/^ *target: /, "", t); print svc "|" src "|" t; src="" } }
' <<<"${cfg}")"
check "backend /staging is the chosen shared folder" "arm-backend|${STAGING_PATH}|/staging" "$(grep '^arm-backend|.*|/staging$' <<<"${mounts_staged}")"
check "backend is told the staging folder for spawned containers" "${STAGING_PATH}" "$(backend_env ARM_HOST_STAGING_PATH)"
check "backend gets time to stop a copy at a chunk boundary" "30s" "$(awk '/^  arm-backend:$/ {f=1} f && /stop_grace_period:/ {print $2; exit}' <<<"${cfg}")"

# --- the SELinux overlay, written from and layered on this config -----------------
# A raw folder inside the arm folder with a long, spaced name, which compose
# folds onto a second line. The overlay must layer cleanly, leave every bind
# mount's source as it was, and label the raw folder under its full path.
# JSON output is read here, so the check does not share the overlay's YAML reader.
RAW_PATH="${ARM_DIR}/raw/A folder name long enough that compose config folds it/onto a second line"
mkdir -p "${RAW_PATH}"
write_host_overlay
cfg="$(compose config)"
if [[ "$(grep -A 1 '^        source: .*/A folder name long' <<<"${cfg}" | tail -n 1)" == "          "[!\ ]* ]]; then
    echo "ok   - compose folds the long raw path (the case under test)"
else
    echo "note - this compose does not fold long lines; test-armctl.sh's fixture covers the folded form"
fi
compose config --format json > "${TMP}/before.json"
rc=0; write_selinux_overlay "${SELINUX_OVERLAY}" test-stack-contract 2>"${TMP}/selinux.err" || rc=$?
check "the SELinux overlay is written from the real config" "0" "$rc"
use_env_file "${ENV_FILE}"
rc=0; compose config --format json > "${TMP}/after.json" 2>"${TMP}/config.err" || rc=$?
check "the SELinux overlay layers cleanly on the stack" "0" "$rc"
if [[ "$rc" -ne 0 ]]; then cat "${TMP}/config.err" >&2; fi
if command -v python3 >/dev/null 2>&1; then
    result="$(python3 - "${TMP}/before.json" "${TMP}/after.json" <<'PY'
import json, sys

def binds(path):
    with open(path, encoding="utf-8") as f:
        services = json.load(f)["services"]
    return {(name, v["target"]): v for name, svc in services.items()
            for v in svc.get("volumes", []) if v["type"] == "bind"}

before, after = binds(sys.argv[1]), binds(sys.argv[2])
moved = sorted(k for k in before.keys() | after.keys()
               if before.get(k, {}).get("source") != after.get(k, {}).get("source"))
print("moved: " + (repr(moved) if moved else "none"))
raw = after.get(("arm-backend", "/raw"), {})
print("raw: " + raw.get("source", "") + " selinux=" + raw.get("bind", {}).get("selinux", ""))
PY
)"
    check "every bind mount keeps its source under the overlay" "moved: none" "$(sed -n 1p <<<"${result}")"
    check "the folded raw folder is labelled under its full path" "raw: ${RAW_PATH} selinux=z" "$(sed -n 2p <<<"${result}")"
else
    echo "skip - python3 not available; overlay sources not compared"
fi

# --- the overlay after the settings move on (armctl compose) ----------------------
# The raw folder moves after the overlay was written (a re-run of `armctl
# install` rewrites the host overlay), and `armctl up` has not run since.
# Layered as it is, the overlay still mounts the old folder. `armctl compose`
# leaves that entry out and keeps the rest.
if ! command -v python3 >/dev/null 2>&1; then
    echo "skip - python3 not available; armctl compose with a moved folder not checked"
    exit "$fail"
fi
OLD_RAW="${RAW_PATH}"
RAW_PATH="${ARM_DIR}/raw/moved"
mkdir -p "${RAW_PATH}"
write_host_overlay
use_env_file "${ENV_FILE}"
compose config --format json > "${TMP}/stale.json"
compose_without_selinux config --format json > "${TMP}/base.json"
rc=0; (cmd_compose config --format json) > "${TMP}/moved.json" 2>"${TMP}/moved.err" || rc=$?
check "armctl compose runs with an overlay the settings have moved past" "0" "$rc"
if [[ "$rc" -ne 0 ]]; then cat "${TMP}/moved.err" >&2; fi
result="$(python3 - "${TMP}/base.json" "${TMP}/stale.json" "${TMP}/moved.json" <<'PY'
import json, sys

def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["services"]

def binds(services):
    return {(name, v["target"]): v for name, svc in services.items()
            for v in svc.get("volumes", []) if v["type"] == "bind"}

base, stale, moved = (load(p) for p in sys.argv[1:4])
b, s, m = binds(base), binds(stale), binds(moved)
print("stale raw: " + s[("arm-backend", "/raw")]["source"])
print("moved raw: " + m[("arm-backend", "/raw")]["source"]
      + " selinux=" + m[("arm-backend", "/raw")].get("bind", {}).get("selinux", ""))
diff = sorted(k for k in b.keys() | m.keys() if b.get(k, {}).get("source") != m.get(k, {}).get("source"))
print("moved: " + (repr(diff) if diff else "none"))
kept = sorted(k for k, v in s.items() if v.get("bind", {}).get("selinux") == "z" and k != ("arm-backend", "/raw")
              and m.get(k, {}).get("bind", {}).get("selinux") != "z")
print("lost labels: " + (repr(kept) if kept else "none"))
# label=disable is there only where /var/run/docker.sock exists; either way
# armctl compose must keep whatever the overlay gave the backend.
opts = [",".join(svc["arm-backend"].get("security_opt", [])) for svc in (stale, moved)]
print("backend security_opt kept: " + ("yes" if opts[0] == opts[1] else repr(opts)))
PY
)"
check "layered as it is, the overlay still mounts the old folder (the case under test)" "stale raw: ${OLD_RAW}" "$(sed -n 1p <<<"${result}")"
check "armctl compose mounts the folder the settings name now, unlabelled" "moved raw: ${RAW_PATH} selinux=" "$(sed -n 2p <<<"${result}")"
check "armctl compose: every bind mount has the source the compose files give it" "moved: none" "$(sed -n 3p <<<"${result}")"
check "armctl compose: the entries that still match keep their labels" "lost labels: none" "$(sed -n 4p <<<"${result}")"
check "armctl compose: the backend keeps its security_opt (label=disable)" "backend security_opt kept: yes" "$(sed -n 5p <<<"${result}")"
check "armctl compose: the warning names the moved mount" "yes" \
    "$(grep -qF "arm-backend /raw: source is now ${RAW_PATH} (the overlay has ${OLD_RAW})" "${TMP}/moved.err" && echo yes || echo no)"

# A release that dropped a service the overlay still labels: compose refuses
# the whole project with the overlay as it is; armctl compose runs without it.
cat >> "${SELINUX_OVERLAY}" <<EOF
  arm-ripper-sr0:
    volumes:
      - type: bind
        source: "${ARM_DIR}/certs/arm-ca.crt"
        target: "/etc/ssl/arm/arm-ca.crt"
        read_only: true
        bind:
          selinux: z
EOF
rc=0; compose config -q 2>/dev/null || rc=$?
check "with an overlay naming a dropped service, compose refuses the project (the case under test)" "1" "$rc"
rc=0; (cmd_compose config -q) 2>"${TMP}/retired.err" || rc=$?
check "armctl compose runs with an overlay naming a dropped service" "0" "$rc"
check "armctl compose: the warning names the dropped service" "yes" \
    "$(grep -qF "arm-ripper-sr0: no longer defined" "${TMP}/retired.err" && echo yes || echo no)"
check "armctl compose leaves no copy of the overlay behind" "" \
    "$(find "${ARM_DIR}/.armctl" -name 'selinux-overlay.*' ! -name selinux-overlay.yml)"

# --- what the overlay does to each kind of bind mount, on this Compose --------
# Compose hands `selinux: z` to Docker only on a mount it passes as a -v string:
# one with no bind: block, or create_host_path on and no propagation or
# recursive (bindRequiresMountAPI in compose's create.go). The overlay must
# label exactly those, leave the rest as they were, and never change whether a
# missing folder is created. One mount of each kind, in a folder that stands in
# for the arm folder; labels and filesystems are stubbed, compose is real.
# `bind: {}` is the one that differs: on in Compose 5, off in Compose 2.40.
KINDS="${TMP}/kinds"
mkdir -p "${KINDS}/arm/short" "${KINDS}/arm/nobind" "${KINDS}/arm/emptybind" \
    "${KINDS}/arm/off" "${KINDS}/arm/prop" "${KINDS}/arm/rec"
cat > "${KINDS}/compose.yml" <<'EOF'
name: kinds
services:
  s:
    image: busybox
    volumes:
      - ./arm/short:/short
      - type: bind
        source: ./arm/nobind
        target: /nobind
      - type: bind
        source: ./arm/emptybind
        target: /emptybind
        bind: {}
      - type: bind
        source: ./arm/off
        target: /off
        bind:
          create_host_path: false
      - type: bind
        source: ./arm/prop
        target: /prop
        bind:
          propagation: rslave
      - type: bind
        source: ./arm/rec
        target: /rec
        bind:
          create_host_path: true
          recursive: readonly
EOF
kinds_compose() { docker compose --project-directory "${KINDS}" "$@"; }
(
    ARM_DIR="${KINDS}/arm"
    SELINUX_CHP_UNSTATED=""
    selinux_compose_style
    echo "${SELINUX_CHP_UNSTATED}" > "${KINDS}/unstated"
    selinux_is_socket() { return 1; }
    selinux_label_type() { echo user_home_t; }
    selinux_fs_type() { echo ext2/ext3; }
    kinds_compose -f "${KINDS}/compose.yml" config | selinux_overlay_from_config test > "${KINDS}/overlay.yml" 2> "${KINDS}/notes.txt"
)
kinds_compose -f "${KINDS}/compose.yml" config --format json > "${KINDS}/base.json"
rc=0; kinds_compose -f "${KINDS}/compose.yml" -f "${KINDS}/overlay.yml" config --format json > "${KINDS}/merged.json" || rc=$?
check "kinds: the overlay layers on cleanly" "0" "$rc"
result="$(python3 - "${KINDS}/base.json" "${KINDS}/merged.json" <<'PY'
import copy, json, sys

def mounts(path):
    with open(path, encoding="utf-8") as f:
        return {v["target"]: v for v in json.load(f)["services"]["s"]["volumes"]}

base, merged = mounts(sys.argv[1]), mounts(sys.argv[2])
# How this Compose prints a mount that creates its folder: the short form's.
creates = base["/short"].get("bind")
print("emptybind creates: " + ("yes" if base["/emptybind"].get("bind") == creates else "no"))
for target in sorted(base):
    b, m = base[target], merged[target]
    if (m.get("bind") or {}).get("selinux") != "z":
        print(target + ": " + ("untouched" if m == b else "CHANGED " + repr((b, m))))
        continue
    plain = copy.deepcopy(m)
    del plain["bind"]["selinux"]
    rest = {k: v for k, v in plain.items() if k != "bind"}
    same = rest == {k: v for k, v in b.items() if k != "bind"} and plain["bind"] == creates
    print(target + ": " + ("labelled, still creates its folder" if same else "CHANGED " + repr((b, m))))
PY
)"
emptybind="$(sed -n 's/^emptybind creates: //p' <<<"${result}")"
check "kinds: the probe reads bind: {} as this Compose prints it" \
    "$([[ "${emptybind}" == yes ]] && echo 1 || echo 0)" "$(cat "${KINDS}/unstated")"
for target in /short /nobind; do
    check "kinds: ${target} is labelled and still creates its folder" "${target}: labelled, still creates its folder" \
        "$(grep "^${target}: " <<<"${result}")"
done
if [[ "${emptybind}" == yes ]]; then
    check "kinds: /emptybind (create_host_path on here) is labelled the same way" \
        "/emptybind: labelled, still creates its folder" "$(grep '^/emptybind: ' <<<"${result}")"
else
    check "kinds: /emptybind (create_host_path off here) is left as it was" "/emptybind: untouched" "$(grep '^/emptybind: ' <<<"${result}")"
fi
for target in /off /prop /rec; do
    check "kinds: ${target}, which Compose would pass through the Mount API, is left as it was" \
        "${target}: untouched" "$(grep "^${target}: " <<<"${result}")"
done
check "kinds: /off gets the chcon hint with its reason" "yes" \
    "$(grep -qF "${KINDS}/arm/off is labelled user_home_t, which containers cannot use, and Compose cannot relabel it: its create_host_path is off," "${KINDS}/notes.txt" && echo yes || echo no)"
kinds_hint() { grep -F "${KINDS}/arm/$1 is labelled" "${KINDS}/notes.txt" || true; }
check "kinds: /prop's hint names propagation" "yes" \
    "$([[ "$(kinds_hint prop)" == *"it sets propagation: rslave, so Docker"* ]] && echo yes || echo no)"
check "kinds: /rec's hint names recursive" "yes" \
    "$([[ "$(kinds_hint rec)" == *"it sets recursive: readonly, so Docker"* ]] && echo yes || echo no)"

exit "$fail"
