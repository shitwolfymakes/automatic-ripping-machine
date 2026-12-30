#!/usr/bin/env bash
# devtools/test-setup-dev.sh — zero-infra assertions that the dev installer
# and the compose template do not enumerate drives.
# Uses `docker compose config` when docker is present, grep otherwise.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/.." && pwd)"
SETUP="${ROOT}/devtools/setup-dev.sh"
TEMPLATE="${ROOT}/docker-compose.yml.example"
LIB="${ROOT}/deploy/lib"

fail=0
check() {  # check <label> <expected-rc> <actual-rc>
    local label="$1" want="$2" got="$3"
    if [[ "${want}" == "${got}" ]]; then echo "ok   - ${label}"; else echo "FAIL - ${label} (want rc=${want}, got rc=${got})"; fail=1; fi
}
absent() {  # absent <label> <pattern> <file>
    local rc=0; grep -qE -- "$2" "$3" || rc=$?
    check "$1" 1 "${rc}"
}
present() {  # present <label> <pattern> <file>
    local rc=0; grep -qE -- "$2" "$3" || rc=$?
    check "$1" 0 "${rc}"
}

# --- setup-dev.sh: no drive enumeration -------------------------------------
absent "setup-dev has no lsscsi"                'lsscsi'                    "${SETUP}"
absent "setup-dev has no ARM_DRIVE_SERIAL"      'ARM_DRIVE_SERIAL'          "${SETUP}"
absent "setup-dev has no ripper sentinel"       'arm-ripper services'       "${SETUP}"
absent "setup-dev has no per-ripper leaf certs" 'arm-ripper-sr'             "${SETUP}"
absent "setup-dev has no detect_optical_drives" 'detect_optical_drives'     "${SETUP}"
absent "setup-dev has no ensure_ripper_certs"   'ensure_ripper_certs'       "${SETUP}"
present "setup-dev udev rule covers every optical drive" 'KERNEL=="sr\[0-9\]\*", ENV\{UDISKS_AUTO\}="0"' "${LIB}/udev.sh"
absent "setup-dev udev rule no longer scopes by ID_PATH" 'ID_PATH'          "${SETUP}"

# --- setup-dev.sh: transcode image variants ----------------------------------
absent  "setup-dev has no probe_encoder_caps"          'probe_encoder_caps'   "${SETUP}"
absent  "setup-dev no longer runs --probe-encoders"    '--probe-encoders'     "${SETUP}"
for f in "${LIB}"/*.sh; do
    for pat in 'lsscsi' 'ARM_DRIVE_SERIAL' 'arm-ripper-sr' 'detect_optical_drives' 'ID_PATH' 'probe_encoder_caps' '--probe-encoders' '^[^#]*--remove-orphans'; do
        absent "$(basename "${f}") has no ${pat}" "${pat}" "${f}"
    done
done
present "setup-dev filter names arm-transcode-intel"   '^ *arm-transcode-intel\)$' "${LIB}/lifecycle.sh"
present "setup-dev filter names arm-transcode-amd"     '^ *arm-transcode-amd\)$'   "${LIB}/lifecycle.sh"
present "detect_gpus emits empty encoder_kinds"        'encoder_kinds\\":\[\]\}' "${LIB}/detect.sh"

# select_up_services, run for real against stubbed compose/detect_gpus: prints
# the services it would build ("ALL" when nothing is skipped).
select_defs="$(awk '/^DETECTED_GPUS=""$/,/^}$/' "${LIB}/detect.sh"; awk '/^UP_SERVICES=\(\)$/,/^}$/' "${LIB}/lifecycle.sh")"
selected() {  # selected <ripper_only> <remote_host 0|1> <ARM_GPUS json>
    # The variables and stubs below are consumed by the eval'd setup-dev code.
    # shellcheck disable=SC2034,SC2317,SC2329
    (
        # shellcheck source=/dev/null
        source "${LIB}/common.sh"
        RIPPER_ONLY="$1"
        ENV_FILE="$(mktemp)"
        trap 'rm -f "${ENV_FILE}"' EXIT
        [[ "$2" == 1 ]] && echo 'ARM_TRANSCODE_DOCKER_HOST=ssh://transcode-host' > "${ENV_FILE}"
        stub_gpus="$3"
        compose() { printf '%s\n' arm-db arm-backend arm-transcode arm-transcode-intel arm-transcode-amd arm-ripper; }
        detect_gpus() { printf '%s' "${stub_gpus}"; }
        eval "${select_defs}"
        select_up_services
        echo "${UP_SERVICES[*]:-ALL}"
    )
}
qsv='{"vendor":"qsv","device_path":"/dev/dri/renderD128","encoder_kinds":[]}'
amd='{"vendor":"vaapi","device_path":"/dev/dri/renderD129","encoder_kinds":[]}'
check "--ripper-only builds no transcode image (base, intel, amd)" "arm-db arm-backend arm-ripper" "$(selected 1 0 "[${qsv},${amd}]")"
check "no GPU builds base only"            "arm-db arm-backend arm-transcode arm-ripper" "$(selected 0 0 '[]')"
check "qsv GPU adds arm-transcode-intel"   "arm-db arm-backend arm-transcode arm-transcode-intel arm-ripper" "$(selected 0 0 "[${qsv}]")"
check "vaapi GPU adds arm-transcode-amd"   "arm-db arm-backend arm-transcode arm-transcode-amd arm-ripper" "$(selected 0 0 "[${amd}]")"
check "qsv + vaapi GPUs build everything"  "ALL" "$(selected 0 0 "[${qsv},${amd}]")"
check "remote transcode host skips both variants, keeps base" "arm-db arm-backend arm-transcode arm-ripper" "$(selected 0 1 "[${qsv},${amd}]")"

# remove_retired_services, run for real against stubbed compose/docker: prints
# the docker filters it queried and the ids it removed.
retired_defs="$(awk '/^RETIRED_SERVICES=/,/^}$/' "${LIB}/lifecycle.sh")"
retired() {  # retired <compose project name, empty = config fails> <ids docker ps returns>
    # shellcheck disable=SC2034,SC2317,SC2329
    (
        # shellcheck source=/dev/null
        source "${LIB}/common.sh"
        stub_project="$1" stub_ids="$2"
        compose() { [[ -n "${stub_project}" ]] && printf 'name: %s\n\nservices:\n' "${stub_project}"; }
        docker() {
            case "$1" in
                ps) printf 'ps %s %s\n' "$4" "$6" >&2; [[ -n "${stub_ids}" ]] && printf '%s\n' "${stub_ids}" ;;
                rm) shift; printf 'rm %s\n' "$*" >&2 ;;
            esac
        }
        eval "${retired_defs}"
        remove_retired_services 2>&1 >/dev/null | tr '\n' ';'
    )
}
check "retired arm-ui-neu container is removed by project + service label" \
    "ps label=com.docker.compose.project=armv3 label=com.docker.compose.service=arm-ui-neu;rm -f c0ffee;" \
    "$(retired armv3 c0ffee)"
check "no retired container: nothing removed" \
    "ps label=com.docker.compose.project=armv3 label=com.docker.compose.service=arm-ui-neu;" \
    "$(retired armv3 '')"
check "unreadable compose config: no docker calls" "" "$(retired '' c0ffee)"
present "up removes retired services"   '^    remove_retired_services$' "${SETUP}"
present "up re-issues the UI certificate for a new address" '^    refresh_ui_leaf$' "${SETUP}"
present "up restarts arm-ui after a re-issued certificate"  '^    restart_ui_for_new_leaf$' "${SETUP}"

# remove_spawned_containers + respawn_rippers_if_needed, run for real against
# stubbed compose/docker: prints RIPPERS_REMOVED and whether the backend was
# restarted. The backend respawns rippers only at startup, so a deploy that
# leaves it running must restart it.
spawn_defs="$(awk '/^RIPPERS_REMOVED=0$/,/^}$/' "${LIB}/lifecycle.sh"; awk '/^optical_rippers\(\) \{/,/^}$/' "${LIB}/lifecycle.sh"; awk '/^remove_spawned_containers\(\) \{/,/^}$/' "${LIB}/lifecycle.sh"; awk '/^backend_started_at\(\) \{$/,/^}$/' "${LIB}/lifecycle.sh"; awk '/^respawn_rippers_if_needed\(\) \{/,/^}$/' "${LIB}/lifecycle.sh")"
respawn() {  # respawn <ripper ids> <transcoder ids> <StartedAt before> <StartedAt after>
    # shellcheck disable=SC2034,SC2317,SC2329
    (
        # shellcheck source=/dev/null
        source "${LIB}/common.sh"
        stub_rippers="$1" stub_tasks="$2" before="$3" stub_after="$4" stub_virtual="${5:-}" stub_mode="${6:-}"
        BACKEND_SERVICE=arm-backend
        compose() {
            case "$1" in
                ps) [[ -n "${stub_after}" ]] && echo backend-id ;;
                restart) echo "restart $2" >&2 ;;
            esac
        }
        docker() {
            case "$1" in
                ps) case "$4" in
                        label=arm.drive_id) [[ -n "${stub_rippers}" ]] && printf '%s\n' "${stub_rippers}" ;;
                        label=arm.task_id) [[ -n "${stub_tasks}" ]] && printf '%s\n' "${stub_tasks}" ;;
                        label=arm.virtual) [[ -n "${stub_virtual}" ]] && printf '%s\n' "${stub_virtual}" ;;
                    esac ;;
                rm) [[ -n "${rm_log:-}" ]] && echo "${*:3}" >> "${rm_log}" ;;
                inspect) echo "${stub_after}" ;;
            esac
            return 0
        }
        eval "${spawn_defs}"
        remove_spawned_containers "${stub_mode}" >/dev/null
        out="$(respawn_rippers_if_needed "${before}" 2>&1 >/dev/null)"
        echo "removed=${RIPPERS_REMOVED} ${out:-no-restart}"
    )
}
check "ripper removed, backend kept running: backend restarted" \
    "removed=1 restart arm-backend" "$(respawn r1 '' T1 T1)"
check "ripper removed, backend recreated by compose: no restart" \
    "removed=1 no-restart" "$(respawn r1 '' T1 T2)"
check "only a transcoder removed: no restart" \
    "removed=0 no-restart" "$(respawn '' t1 T1 T1)"
check "nothing removed: no restart" \
    "removed=0 no-restart" "$(respawn '' '' T1 T1)"
# removed_ids <ripper ids> <virtual ids> <mode>: the container ids
# remove_spawned_containers hands to `docker rm`, space-separated.
removed_ids() {
    local log
    log="$(mktemp)"
    rm_log="${log}" respawn "$1" '' T1 T1 "$2" "${3:-}" >/dev/null
    tr '\n' ' ' < "${log}" | sed 's/ *$//'
    rm -f "${log}"
}
check "deploy-up removes optical rippers" "r1 r2" "$(removed_ids $'r1\nr2' '' --preserve-iso)"
check "deploy-up keeps ISO rippers and removes optical rippers" "r1" "$(removed_ids $'r1\nv1' 'v1' --preserve-iso)"
check "down removes ISO and optical rippers" "r1 v1" "$(removed_ids $'r1\nv1' 'v1')"
check "only an ISO ripper: nothing removed, no restart" \
    "removed=0 no-restart" "$(respawn 'v1' '' T1 T1 'v1' --preserve-iso)"
check "backend was not running before up: no restart" \
    "removed=1 no-restart" "$(respawn r1 '' '' T2)"
present "up restarts a kept backend after removing rippers" '^    respawn_rippers_if_needed "\$\{BACKEND_STARTED_BEFORE\}"$' "${SETUP}"
absent  "setup-dev never runs --remove-orphans" '^[^#]*--remove-orphans' "${SETUP}"

# --- shared library: dev output is unchanged ---------------------------------
# What a `bind:` block without create_host_path means (deploy/lib/selinux.sh):
# fixed for the snippets below, whose compose is stubbed, so none of them asks
# the Compose on this machine. 0 is Compose 2.40's reading. The `down` test
# further on runs real Compose and asks it.
# shellcheck disable=SC2034 # read by the library dev_out loads
SELINUX_CHP_UNSTATED=0
# dev_out <snippet>: run a snippet with the library loaded the way setup-dev.sh
# loads it. The golden strings below are the exact text setup-dev.sh prints
# through the functions in deploy/lib/.
dev_out() {
    # shellcheck disable=SC2034,SC1090
    (
        ARM_HINT_FORCE_CMD="bash devtools/setup-dev.sh up --force"
        ARM_HINT_IMAGES_READY="Images are built"
        ARM_HINT_LOGS_CMD="docker compose logs"
        ARM_HINT_RIPPER_ONLY="--ripper-only"
        ARM_UDEV_MANAGED_BY="devtools/setup-dev.sh"
        FORCE=0 NO_BACKUP=0 RIPPER_ONLY=0
        for lib in common detect certs udev lifecycle selinux; do source "${LIB}/${lib}.sh"; done
        eval "$1"
    )
}
check "arm_say prints the ==> prefix"      "==> hello"       "$(dev_out 'arm_say hello')"
check "arm_sub prints the line verbatim"   "    (detail)"    "$(dev_out 'arm_sub "    (detail)"')"
check "arm_warn prints WARNING: to stderr" "WARNING: careful" "$(dev_out 'arm_warn careful' 2>&1 >/dev/null)"
check "arm_err prints ERROR: to stderr"    "ERROR: broken"   "$(dev_out 'arm_err broken' 2>&1 >/dev/null)"

want_guard=$'ERROR: backend-spawned containers have ACTIVE work:\n         t1 (transcoder)\n       Removing them would kill the rip or transcode in progress. Images are built;\n       nothing has been backed up, removed or restarted yet.\n       Wait for the job to finish, or re-run the same command with --force, e.g.:\n         bash devtools/setup-dev.sh up --force'
# shellcheck disable=SC2016  # the snippet expands inside dev_out's eval, not here
got_guard="$(dev_out 'docker() { [[ "$3" == "label=arm.task_id" ]] && echo t1; return 0; }; guard_running_spawned' 2>&1 >/dev/null || true)"
check "guard refusal text is unchanged" "${want_guard}" "${got_guard}"

want_abort=$'ERROR: pre-deploy database backup failed: boom\n       Aborting before anything is removed or restarted; the running stack is untouched.\n       Fix the cause, or re-run with --no-backup to deploy without a backup.'
check "backup abort text is unchanged" "${want_abort}" "$(dev_out 'backup_abort boom' 2>&1 >/dev/null || true)"

check "udev rule header names setup-dev" \
    "# Managed by devtools/setup-dev.sh — do not edit by hand." \
    "$(dev_out build_udev_rule_content | head -n 1)"
check "udev rule body is the host-wide rule" \
    'SUBSYSTEM=="block", KERNEL=="sr[0-9]*", ENV{UDISKS_AUTO}="0"' \
    "$(dev_out build_udev_rule_content | tail -n 1)"

# shellcheck disable=SC2016  # the snippet expands inside dev_out's eval, not here
check "ripper-only GPU message is unchanged" \
    "==> --ripper-only: skipping GPU detection, ARM_GPUS=[]" \
    "$(dev_out 'ENV_FILE="$(mktemp)"; RIPPER_ONLY=1; refresh_arm_gpus; rm -f "${ENV_FILE}"')"

# shellcheck disable=SC2016  # the snippet expands inside dev_out's eval, not here
check "env_set appends a new key" "A=1;B=2;" \
    "$(dev_out 'f="$(mktemp)"; echo A=1 > "$f"; env_set B 2 "$f"; tr "\n" ";" < "$f"; rm -f "$f"')"
# shellcheck disable=SC2016  # the snippet expands inside dev_out's eval, not here
check "env_set replaces an existing key, even the only one" "A=x|y&z;" \
    "$(dev_out 'f="$(mktemp)"; echo A=1 > "$f"; env_set A "x|y&z" "$f"; tr "\n" ";" < "$f"; rm -f "$f"')"
# shellcheck disable=SC2016  # the snippet expands inside dev_out's eval, not here
check "env_set keeps a key where it was" "A=1;B=9;C=3;" \
    "$(dev_out 'f="$(mktemp)"; printf "A=1\nB=2\nC=3\n" > "$f"; env_set B 9 "$f"; tr "\n" ";" < "$f"; rm -f "$f"')"
# shellcheck disable=SC2016  # the snippet expands inside dev_out's eval, not here
check "env_set keeps a backslash in the value" 'A=a\nb;' \
    "$(dev_out 'f="$(mktemp)"; echo A=1 > "$f"; env_set A "a\\nb" "$f"; tr "\n" ";" < "$f"; rm -f "$f"')"
# shellcheck disable=SC2016  # the snippet expands inside dev_out's eval, not here
check "env_set leaves one copy of a duplicated key" "A=1;B=9;" \
    "$(dev_out 'f="$(mktemp)"; printf "A=1\nB=2\nB=3\n" > "$f"; env_set B 9 "$f"; tr "\n" ";" < "$f"; rm -f "$f"')"
# shellcheck disable=SC2016  # the snippet expands inside dev_out's eval, not here
check "env_unset removes a key" "B=2;" \
    "$(dev_out 'f="$(mktemp)"; printf "A=1\nB=2\n" > "$f"; env_unset A "$f"; tr "\n" ";" < "$f"; rm -f "$f"')"
check "detect_cdrom_gid falls back to 44" "44" \
    "$(dev_out 'getent() { return 2; }; detect_cdrom_gid')"

# No message literal may remain outside the helpers: everything goes through them.
rc=0; grep -nE '"(==> |ERROR: |WARNING: )' "${LIB}"/detect.sh "${LIB}"/certs.sh "${LIB}"/udev.sh "${LIB}"/lifecycle.sh "${LIB}"/selinux.sh >/dev/null || rc=$?
check "library prints only through the output helpers" 1 "${rc}"
present "setup-dev loads the shared library" 'deploy/lib/\$\{lib\}\.sh' "${SETUP}"
present "setup-dev loads the SELinux library" '^for lib in .* selinux; do$' "${SETUP}"
present "setup-dev writes the SELinux overlay on every run" '^apply_selinux_labels$' "${SETUP}"
cfl() { dev_out "selinux_compose_files '$1' '${2:-:}' docker-compose.selinux.yml $3"; }
check "selinux list: empty starts from the default"            "docker-compose.yml:docker-compose.selinux.yml" "$(cfl '' '' 0)"
check "selinux list: empty with an override includes it"      "docker-compose.yml:docker-compose.override.yml:docker-compose.selinux.yml" "$(cfl '' '' 1)"
check "selinux list: an override created later is added"      "docker-compose.yml:docker-compose.override.yml:docker-compose.selinux.yml" "$(cfl 'docker-compose.yml:docker-compose.selinux.yml' '' 1)"
check "selinux list: a deleted override is dropped"            "docker-compose.yml:docker-compose.selinux.yml" "$(cfl 'docker-compose.yml:docker-compose.override.yml:docker-compose.selinux.yml' '' 0)"
check "selinux list: an up-to-date list is unchanged"          "docker-compose.yml:docker-compose.override.yml:docker-compose.selinux.yml" "$(cfl 'docker-compose.yml:docker-compose.override.yml:docker-compose.selinux.yml' '' 1)"
check "selinux list: other entries keep their order, overlay last" "a.yml:docker-compose.yml:b.yml:docker-compose.override.yml:docker-compose.selinux.yml" "$(cfl 'a.yml:docker-compose.yml:docker-compose.selinux.yml:b.yml' '' 1)"
check "selinux list: a custom separator is kept"               "docker-compose.yml;docker-compose.override.yml;docker-compose.selinux.yml" "$(cfl 'docker-compose.yml;docker-compose.selinux.yml' ';' 1)"
check "selinux list: a list naming only the overlay gets the default" "docker-compose.yml:docker-compose.selinux.yml" "$(cfl 'docker-compose.selinux.yml' '' 0)"
present "setup-dev prepares the overlay before any compose command" '^selinux_dev_prepare "\$\{ROOT_DIR\}" "\$\{SELINUX_OVERLAY_NAME\}"$' "${SETUP}"

# se_dev <.env content> <override yes|no> <snippet>: run <snippet> in a scratch
# checkout with setup-dev's own apply_selinux_labels loaded, then print the
# COMPOSE_FILE that .env ends with and the overlay file (| for newlines).
se_dev() {
    local root
    root="$(mktemp -d)"
    printf '%b' "$1" > "${root}/.env"
    if [[ "$2" == yes ]]; then : > "${root}/docker-compose.override.yml"; fi
    # shellcheck disable=SC2016 # expanded inside dev_out's eval
    SE_ROOT="${root}" SE_CMD="$3" dev_out '
        unset COMPOSE_FILE
        ROOT_DIR="${SE_ROOT}"; ENV_FILE="${SE_ROOT}/.env"; ARM_DIR="${SE_ROOT}/arm"
        SELINUX_OVERLAY_NAME="docker-compose.selinux.yml"
        SELINUX_OVERLAY="${ROOT_DIR}/${SELINUX_OVERLAY_NAME}"
        eval "$(sed -n "/^apply_selinux_labels() {/,/^}/p" "'"${SETUP}"'")"
        eval "${SE_CMD}"
        printf "ENV=%s\n" "$(env_file_value COMPOSE_FILE)"
        if [[ -f "${SELINUX_OVERLAY}" ]]; then printf "FILE=%s\n" "$(tr "\n" "|" < "${SELINUX_OVERLAY}")"; else echo FILE=none; fi
    ' 2>&1
    rm -rf "${root}"
}
se_has() {  # se_has <label> <needle> <haystack>
    check "$1" yes "$([[ "$3" == *"$2"* ]] && echo yes || echo no)"
}
se_lacks() {  # se_lacks <label> <needle> <haystack>
    check "$1" no "$([[ "$3" == *"$2"* ]] && echo yes || echo no)"
}
# shellcheck disable=SC2016 # the snippets expand inside se_dev's eval
ADD='selinux_sync_compose_files add "${ROOT_DIR}" "${SELINUX_OVERLAY_NAME}"'
# shellcheck disable=SC2016
KEEP='selinux_sync_compose_files keep "${ROOT_DIR}" "${SELINUX_OVERLAY_NAME}"'
# shellcheck disable=SC2016
PREP='selinux_dev_prepare "${ROOT_DIR}" "${SELINUX_OVERLAY_NAME}"'

out="$(se_dev 'A=1\n' no "${ADD}")"
se_has "selinux sync: add with no COMPOSE_FILE starts from the default" "ENV=docker-compose.yml:docker-compose.selinux.yml" "$out"
se_has "selinux sync: add says what it set" "==> SELinux: COMPOSE_FILE in .env is now docker-compose.yml:docker-compose.selinux.yml" "$out"
out="$(se_dev 'A=1\n' yes "${ADD}")"
se_has "selinux sync: add keeps an existing override" "ENV=docker-compose.yml:docker-compose.override.yml:docker-compose.selinux.yml" "$out"
out="$(se_dev 'A=1\n' no "${ADD}; ${ADD}")"
check "selinux sync: a second add changes nothing and says nothing" 1 "$(grep -c 'COMPOSE_FILE in .env is now' <<<"$out")"
out="$(se_dev 'A=1\n' yes "${KEEP}")"
check "selinux sync: keep leaves a .env without the overlay alone" 1 "$(grep -cx 'ENV=' <<<"$out")"
se_lacks "selinux sync: keep adds nothing" "docker-compose.selinux.yml" "$out"
out="$(se_dev 'COMPOSE_FILE=docker-compose.yml:docker-compose.override.yml:docker-compose.selinux.yml\n' no "${KEEP}")"
se_has "selinux sync: keep drops a deleted override" "ENV=docker-compose.yml:docker-compose.selinux.yml" "$out"
out="$(se_dev 'COMPOSE_PATH_SEPARATOR=;\nCOMPOSE_FILE=a.yml;docker-compose.selinux.yml\n' yes "${KEEP}")"
se_has "selinux sync: keep uses the .env separator" "ENV=a.yml;docker-compose.override.yml;docker-compose.selinux.yml" "$out"
out="$(se_dev 'A=1\n' no "COMPOSE_FILE=docker-compose.yml; ${ADD}")"
se_has "selinux sync: a COMPOSE_FILE in the shell without the overlay is warned about" \
    "WARNING: SELinux: COMPOSE_FILE is set in your shell (docker-compose.yml)" "$out"
out="$(se_dev 'A=1\n' no "COMPOSE_FILE=docker-compose.yml:docker-compose.selinux.yml; ${ADD}")"
se_lacks "selinux sync: a shell COMPOSE_FILE that names the overlay is fine" "set in your shell" "$out"

out="$(se_dev '# docker-compose.selinux.yml is mentioned in a comment\n' no "${PREP}")"
se_has "selinux prepare: a comment naming the overlay creates no file" "FILE=none" "$out"
out="$(se_dev 'COMPOSE_FILE=docker-compose.yml:docker-compose.selinux.yml\n' yes "${PREP}")"
se_has "selinux prepare: a listed overlay that is missing is created empty" "FILE=services: {}|" "$out"
se_has "selinux prepare: a listed overlay keeps the override in step" "ENV=docker-compose.yml:docker-compose.override.yml:docker-compose.selinux.yml" "$out"

# setup-dev's apply_selinux_labels, end to end with compose stubbed.
# shellcheck disable=SC2016 # expanded inside se_dev
SE_NEEDED='selinux_labels_needed() { return 0; }; selinux_label_type() { echo user_home_t; }
    mkdir -p "${ARM_DIR}/db"
    compose() { printf "services:\n  arm-db:\n    volumes:\n      - type: bind\n        source: %s/db\n        target: /var/lib/postgresql\n" "${ARM_DIR}"; }'
out="$(se_dev 'A=1\n' no "${SE_NEEDED}; apply_selinux_labels")"
se_has "selinux apply: needed: the overlay joins COMPOSE_FILE" "ENV=docker-compose.yml:docker-compose.selinux.yml" "$out"
se_has "selinux apply: needed: the overlay names setup-dev as its writer" "FILE=# Generated by devtools/setup-dev.sh" "$out"
se_has "selinux apply: needed: the arm folder's mounts are labelled" 'target: "/var/lib/postgresql"|        bind:|          create_host_path: true|          selinux: z' "$out"
out="$(se_dev 'A=1\n' no 'selinux_labels_needed() { return 1; }; apply_selinux_labels')"
se_has "selinux apply: not needed: no file is written" "FILE=none" "$out"
check "selinux apply: not needed: COMPOSE_FILE is left alone" 1 "$(grep -cx 'ENV=' <<<"$out")"
se_lacks "selinux apply: not needed: nothing is said" "SELinux" "$out"
# shellcheck disable=SC2016 # expanded inside se_dev
out="$(se_dev 'COMPOSE_FILE=docker-compose.yml:docker-compose.selinux.yml\n' no \
    'printf "old\n" > "${SELINUX_OVERLAY}"; selinux_labels_needed() { return 1; }; apply_selinux_labels')"
se_has "selinux apply: no longer needed: the overlay is emptied, not removed" "FILE=services: {}|" "$out"
se_has "selinux apply: no longer needed: COMPOSE_FILE still names it" "ENV=docker-compose.yml:docker-compose.selinux.yml" "$out"
present "the generated SELinux overlay is gitignored" '^/docker-compose\.selinux\.yml$' "${ROOT}/.gitignore"

# --- setup-dev.sh down with an overlay an earlier `up` wrote ------------------
# The real script, in a scratch checkout whose docker-compose.yml is the
# template. `docker` is a stub: `compose config` and `compose version` (global
# flags before them included, as the SELinux probe passes) go to the real
# docker compose, and every other compose command loads the project for real
# (`compose config -q`) before it is recorded, as compose would. No daemon is
# touched.
if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    DOWN="$(mktemp -d)"
    REAL_DOCKER="$(command -v docker)"
    mkdir -p "${DOWN}/bin" "${DOWN}/root/devtools" "${DOWN}/root/deploy"
    cat > "${DOWN}/bin/docker" <<'STUB'
#!/usr/bin/env bash
echo "docker $*" >> "${DOWN_LOG}"
[[ "$1" == compose ]] || exit 0
for arg in "$@"; do
    case "${arg}" in version|config) exec "${REAL_DOCKER}" "$@" ;; esac
done
exec "${REAL_DOCKER}" compose config -q
STUB
    chmod +x "${DOWN}/bin/docker"
    cp "${SETUP}" "${DOWN}/root/devtools/"
    cp -R "${LIB}" "${DOWN}/root/deploy/lib"
    cp "${TEMPLATE}" "${DOWN}/root/docker-compose.yml"
    # down_prepare <.env COMPOSE_FILE> <overlay plan, or - for no overlay file>
    # [override text]: a fresh scratch .env, overlay and override.
    down_prepare() {
        local root="${DOWN}/root"
        rm -f "${root}/.env" "${root}/docker-compose.selinux.yml" "${root}/docker-compose.override.yml"
        cp "${ROOT}/.env.example" "${root}/.env"
        printf 'COMPOSE_FILE=%s\n' "$1" >> "${root}/.env"
        if [[ "$2" != - ]]; then
            dev_out 'selinux_emit_overlay devtools/setup-dev.sh' <<<"$2" > "${root}/docker-compose.selinux.yml"
        fi
        if [[ -n "${3:-}" ]]; then printf '%s\n' "$3" > "${root}/docker-compose.override.yml"; fi
    }
    # down_run <down_prepare's arguments>: prepare, run `setup-dev.sh down`, and
    # print its output, rc, whether it stopped the stack, and the overlay.
    down_run() {
        local root="${DOWN}/root" rc=0
        down_prepare "$@"
        : > "${DOWN}/log"
        env -u COMPOSE_FILE PATH="${DOWN}/bin:${PATH}" DOWN_LOG="${DOWN}/log" REAL_DOCKER="${REAL_DOCKER}" \
            bash "${root}/devtools/setup-dev.sh" down > "${DOWN}/out" 2>&1 || rc=$?
        cat "${DOWN}/out"
        echo "rc=${rc}"
        echo "RAN=$(grep -c '^docker compose down$' "${DOWN}/log")"
        if [[ -f "${root}/docker-compose.selinux.yml" ]]; then
            printf 'OVERLAY:\n%s\n' "$(cat "${root}/docker-compose.selinux.yml")"
        fi
    }
    # down_config: what a manual `docker compose config` in the scratch checkout
    # gives (with .env's COMPOSE_FILE), or FAILED.
    down_config() {
        (cd "${DOWN}/root" && env -u COMPOSE_FILE "${REAL_DOCKER}" compose config 2>/dev/null) || echo FAILED
    }
    R="${DOWN}/root"
    mkdir -p "${R}/arm/raw" "${R}/arm/raw-new" "${R}/arm/db" "${R}/arm/certs"
    LISTED="docker-compose.yml:docker-compose.selinux.yml"
    # The entries an `up` wrote are read from this checkout's own `docker
    # compose config` (through the same docker `down` runs), as `up` reads
    # them, with the reader asking that Compose what a bare `bind:` means.
    # Compose versions print the same mount differently (2.40 adds
    # `create_host_path: true` to every short-form bind, Compose 5 prints
    # `bind: {}`), so a hand-written entry matches only one of them.
    down_prepare docker-compose.yml -
    MOUNTS="$(cd "${R}" && env -u COMPOSE_FILE DOWN_LOG=/dev/null REAL_DOCKER="${REAL_DOCKER}" \
        "${DOWN}/bin/docker" compose config | dev_out 'SELINUX_CHP_UNSTATED=""; selinux_bind_mounts')"
    down_label() {  # down_label <svc> <target>: that mount, as a plan line
        awk -F'\t' -v s="$1" -v t="$2" '$1 == s && $2 == t { print "label\t" $0 }' <<<"${MOUNTS}"
    }
    RAW_LINE="$(down_label arm-backend /raw)"
    DB_LINE="$(down_label arm-db /var/lib/postgresql)"
    check "selinux down: the template bind-mounts the raw folder" "${R}/arm/raw" "${RAW_LINE##*$'\t'}"
    check "selinux down: the template bind-mounts the database folder" "${R}/arm/db" "${DB_LINE##*$'\t'}"
    # What an `up` wrote while the stack still had arm-ripper-sr0 (retired
    # since; the whole service goes, so how its mount was printed is moot).
    PLAN=$'socket\tarm-backend\n'"${RAW_LINE}"$'\n'"${DB_LINE}"
    PLAN_SR0="${PLAN}"$'\nlabel\tarm-ripper-sr0\t/etc/ssl/arm/arm-ca.crt\t1\t0\t-\t'"${R}"'/arm/certs/arm-ca.crt'

    # The case under test: compose refuses the project with that overlay.
    down_prepare "${LISTED}" "${PLAN_SR0}"
    check "selinux down: an overlay naming a service the template lacks breaks compose (the case under test)" \
        FAILED "$(down_config | tail -n 1)"

    out="$(down_run "${LISTED}" "${PLAN_SR0}")"
    se_has "selinux down: with that overlay, down succeeds" "rc=0" "$out"
    se_has "selinux down: and stops the stack" "RAN=1" "$out"
    se_has "selinux down: says which entry it dropped" "arm-ripper-sr0: no longer defined" "$out"
    se_has "selinux down: names the command that writes it in full" "'bash devtools/setup-dev.sh up' writes it again" "$out"
    se_lacks "selinux down: the dropped service is gone from the overlay" "arm-ripper-sr0" "${out#*OVERLAY:}"
    se_has "selinux down: the backend keeps label=disable" $'  arm-backend:\n    security_opt:\n      - label=disable' "${out#*OVERLAY:}"
    se_has "selinux down: an entry that still matches keeps its label" "source: \"${R}/arm/db\"" "${out#*OVERLAY:}"
    cfg="$(down_config)"
    se_lacks "selinux down: a manual docker compose works again afterwards" "FAILED" "${cfg}"

    # An override repoints /raw after the overlay was written.
    override=$'services:\n  arm-backend:\n    volumes:\n      - ./arm/raw-new:/raw'
    out="$(down_run "docker-compose.yml:docker-compose.override.yml:docker-compose.selinux.yml" "${PLAN}" "${override}")"
    se_has "selinux down: a folder moved by an override: down succeeds" "rc=0" "$out"
    se_has "selinux down: the moved mount is named" "arm-backend /raw: source is now ${R}/arm/raw-new (the overlay has ${R}/arm/raw)" "$out"
    se_lacks "selinux down: the moved mount is gone from the overlay" "target: \"/raw\"" "${out#*OVERLAY:}"
    cfg="$(down_config)"
    se_has "selinux down: a manual docker compose then mounts the folder the override names" "source: ${R}/arm/raw-new" "${cfg}"
    se_lacks "selinux down: and not the old one" "source: ${R}/arm/raw"$'\n' "${cfg}"

    out="$(down_run "${LISTED}" "${PLAN}")"
    before="$(dev_out 'selinux_emit_overlay devtools/setup-dev.sh' <<<"${PLAN}")"
    se_has "selinux down: an overlay that still matches: down succeeds" "rc=0" "$out"
    check "selinux down: an overlay that still matches is left as written" "${before}" "$(cat "${R}/docker-compose.selinux.yml")"
    se_lacks "selinux down: an overlay that still matches: nothing is said" "SELinux" "$out"

    out="$(down_run "${LISTED}" -)"
    se_has "selinux down: a listed overlay that is missing: down succeeds" "rc=0" "$out"
    se_has "selinux down: a listed overlay that is missing is created empty" $'OVERLAY:\nservices: {}' "$out"
    rm -rf "${DOWN}"
else
    echo "skip - docker compose not available; setup-dev.sh down not run"
fi
absent  "setup-dev no longer shells out to install.sh" 'install\.sh" *\\$' "${SETUP}"

# --- compose template -----------------------------------------------------------
absent  "template has no generated region"      'arm-ripper services'       "${TEMPLATE}"
# SELinux labels come from the generated overlay (deploy/lib/selinux.sh), only
# on hosts that need them; a relabel in a committed compose file would relabel
# on every host. RELABEL matches a short-form mount whose options include z or
# Z in any position (`:z`, `:ro,z`, `:Z,ro`) and the long form's `selinux:` key.
RELABEL='^[[:space:]]*-[^#]*:([a-zA-Z]+,)*[zZ](,[a-zA-Z]+)*[[:space:]]*$|^[[:space:]]*selinux:'
relabel_probe="$(mktemp)"
for line in '      - ./a:/b:z' '      - ./a:/b:ro,z' '      - ./a:/b:Z,ro' '          selinux: z'; do
    printf '%s\n' "${line}" > "${relabel_probe}"
    present "the relabel check catches: ${line#"${line%%[! ]*}"}" "${RELABEL}" "${relabel_probe}"
done
for line in '      - ./a:/b:ro' '      - "8081:443"' '      - ./a:/b # not :z' '      - ./zone:/z'; do
    printf '%s\n' "${line}" > "${relabel_probe}"
    absent "the relabel check ignores: ${line#"${line%%[! ]*}"}" "${RELABEL}" "${relabel_probe}"
done
rm -f "${relabel_probe}"
absent  "template hard-codes no SELinux relabel" "${RELABEL}" "${TEMPLATE}"
absent  "release overlay hard-codes no SELinux relabel" "${RELABEL}" "${ROOT}/deploy/docker-compose.release.yml"
absent  "template has no arm-ripper-srN"        'arm-ripper-sr'             "${TEMPLATE}"
present "template has the arm-ripper service"   '^  arm-ripper:$'           "${TEMPLATE}"
present "arm-ripper image defaults like transcode" 'ARM_RIPPER_IMAGE:-arm-ripper:latest' "${TEMPLATE}"
present "arm-ripper build takes MAKEMKV_LOCAL_DIR" 'makemkv-local: \$\{MAKEMKV_LOCAL_DIR:-docker-image://scratch\}' "${TEMPLATE}"
present "arm-ripper build takes MAKEMKV_MIRROR_URL" 'MAKEMKV_MIRROR_URL: \$\{MAKEMKV_MIRROR_URL:-\}' "${TEMPLATE}"
present "mirror password is a build secret from .env" 'environment: MAKEMKV_MIRROR_PASSWORD' "${TEMPLATE}"
present "template has the arm-transcode-intel service" '^  arm-transcode-intel:$' "${TEMPLATE}"
present "template has the arm-transcode-amd service"   '^  arm-transcode-amd:$'   "${TEMPLATE}"
present "arm-transcode-intel image defaults to latest-intel" 'ARM_TRANSCODE_IMAGE_QSV:-arm-transcode:latest-intel' "${TEMPLATE}"
present "arm-transcode-amd image defaults to latest-amd"     'ARM_TRANSCODE_IMAGE_VAAPI:-arm-transcode:latest-amd' "${TEMPLATE}"
present "backend gets /dev/disk read-only"      '/dev/disk:/host-disk:ro'   "${TEMPLATE}"
present "backend receives ARM_RIPPER_IMAGE"     'ARM_RIPPER_IMAGE: \$\{ARM_RIPPER_IMAGE' "${TEMPLATE}"
present "backend forwards ripper poll tunable"  'ARM_RIPPER_POLL_INTERVAL_SECONDS' "${TEMPLATE}"
present "template has the arm-data-init service" '^  arm-data-init:$'        "${TEMPLATE}"
present "backend waits for arm-data-init"      'condition: service_completed_successfully' "${TEMPLATE}"

# --- compose template: ISO library mount ------------------------------------
present "backend mounts the ISO library read-only" 'ARM_HOST_ISO_LIBRARY_PATH:-\./arm/iso-library\}:/ingress:ro' "${TEMPLATE}"
present "backend receives ARM_HOST_ISO_LIBRARY_PATH" 'ARM_HOST_ISO_LIBRARY_PATH: \$\{ARM_HOST_ISO_LIBRARY_PATH:-\}' "${TEMPLATE}"
present "setup-dev creates the iso-library dir" 'iso-library' "${SETUP}"
present "setup-dev fills an empty ARM_HOST_ISO_LIBRARY_PATH" 'env_set ARM_HOST_ISO_LIBRARY_PATH "\$\{ARM_DIR\}/iso-library"' "${SETUP}"
present "setup-dev treats a quoted empty ARM_HOST_ISO_LIBRARY_PATH as empty" 'ISO_LIBRARY_PATH=.*\[:space:\]\]' "${SETUP}"

if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    envfile="$(mktemp)"
    printf 'POSTGRES_USER=a\nPOSTGRES_PASSWORD=b\nPOSTGRES_DB=c\nARM_SERVICE_TOKEN=t\n' > "${envfile}"
    services=""
    services="$(cd "${ROOT}" && docker compose --env-file "${envfile}" -f "${TEMPLATE}" config --services 2>/dev/null)" || true
    rm -f "${envfile}"
    rc=0; grep -qx 'arm-ripper' <<<"${services}" || rc=$?
    check "compose config lists arm-ripper" 0 "${rc}"
    rc=0; grep -q 'arm-ripper-sr' <<<"${services}" || rc=$?
    check "compose config lists no arm-ripper-srN" 1 "${rc}"
    rc=0; grep -qx 'arm-data-init' <<<"${services}" || rc=$?
    check "compose config lists arm-data-init" 0 "${rc}"
    for svc in arm-transcode arm-transcode-intel arm-transcode-amd; do
        rc=0; grep -qx "${svc}" <<<"${services}" || rc=$?
        check "compose config lists ${svc}" 0 "${rc}"
    done
    envfile="$(mktemp)"
    printf 'POSTGRES_USER=a\nPOSTGRES_PASSWORD=b\nPOSTGRES_DB=c\nARM_SERVICE_TOKEN=t\n' > "${envfile}"
    replicas=""
    replicas="$(cd "${ROOT}" && docker compose --env-file "${envfile}" -f "${TEMPLATE}" config 2>/dev/null | awk '/^  arm-ripper:$/{f=1} f && /replicas:/{print $2; exit}')" || true
    rm -f "${envfile}"
    check "arm-ripper has replicas: 0" "0" "${replicas:-missing}"
    envfile="$(mktemp)"
    printf 'POSTGRES_USER=a\nPOSTGRES_PASSWORD=b\nPOSTGRES_DB=c\nARM_SERVICE_TOKEN=t\n' > "${envfile}"
    rendered=""
    rendered="$(cd "${ROOT}" && docker compose --env-file "${envfile}" -f "${TEMPLATE}" config 2>/dev/null)" || true
    rm -f "${envfile}"
    for pair in arm-transcode:base arm-transcode-intel:intel arm-transcode-amd:amd; do
        svc="${pair%%:*}"
        got="$(awk -v s="  ${svc}:" '$0 == s {f=1; next} f && /^  [a-z]/ {exit} f && /target:/ {print $2}' <<<"${rendered}")"
        check "${svc} builds Dockerfile target ${pair#*:}" "${pair#*:}" "${got:-missing}"
        got="$(awk -v s="  ${svc}:" '$0 == s {f=1; next} f && /^  [a-z]/ {exit} f && /replicas:/ {print $2}' <<<"${rendered}")"
        check "${svc} has replicas: 0" "0" "${got:-missing}"
    done
else
    echo "skip - docker compose not available; template checked by grep only"
fi

# --- iso-smoke.sh: ISO-rip API, not a borrowed drive ------------------------
SMOKE="${ROOT}/devtools/iso-smoke.sh"
absent  "iso-smoke no longer mounts per-ripper certs" 'arm-ripper-sr0\.(crt|key)' "${SMOKE}"
absent  "iso-smoke has no arm-ripper-sr0 service"     'RIPPER_SERVICE="arm-ripper-sr0"' "${SMOKE}"
absent  "iso-smoke no longer borrows a drive"         'pause_managed_ripper|ARM_MANUAL_TRIGGER_ISO' "${SMOKE}"
present "iso-smoke uses the ISO rip API"              '/api/iso/rips' "${SMOKE}"
rc=0; bash -n "${SMOKE}" || rc=$?
check "iso-smoke parses" 0 "${rc}"

exit "${fail}"
