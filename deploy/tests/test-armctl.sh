#!/usr/bin/env bash
# shellcheck disable=SC2317,SC2329,SC2034,SC2030,SC2031
# (Stubs below are called indirectly by sourced armctl code, and most checks
# run in subshells on purpose so one check's stubs cannot leak into the next.)
# Zero-infra suite for deploy/armctl.sh and deploy/install/*: no docker, no
# root, no network. Sources armctl.sh through its ARMCTL_SOURCE_ONLY seam.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY="${HERE}/.."

export ARMCTL_SOURCE_ONLY=1
# shellcheck disable=SC1091
source "${DEPLOY}/armctl.sh"
# What a `bind:` block without create_host_path means (lib/selinux.sh): fixed,
# so no check asks the Compose on this machine. 0 is Compose 2.40's reading,
# which the hand-written configs below follow; checks that need Compose 5's
# set 1 themselves.
SELINUX_CHP_UNSTATED=0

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
has() {  # has <label> <needle> <haystack>
    check "$1" "yes" "$( [[ "$3" == *"$2"* ]] && echo yes || echo no )"
}
lacks() {  # lacks <label> <needle> <haystack>
    check "$1" "no" "$( [[ "$3" == *"$2"* ]] && echo yes || echo no )"
}

TMPROOT="$(mktemp -d)"
trap 'rm -rf "$TMPROOT"' EXIT

# new_install <name>: a throwaway arm folder with settings loaded.
new_install() {
    ARM_DIR="${TMPROOT}/$1/arm"
    mkdir -p "${ARM_DIR}/.armctl"
    armctl_settings
    printf 'ARMCTL_PROFILE=full\n' > "${ENV_FILE}"
}

# --- output style -------------------------------------------------------------
check "arm_say: two-space indent" "  hello" "$(arm_say hello)"
check "arm_sub: re-indents the line it is given" "      detail" "$(arm_sub '         detail')"
check "arm_warn: bang, on stderr" "  ! careful" "$(arm_warn careful 2>&1 >/dev/null)"
check "arm_err: ERROR, on stderr" "ERROR: broken" "$(arm_err broken 2>&1 >/dev/null)"

# --- banner -------------------------------------------------------------------
# show_banner <tty 0|1> <cols> <lang>: banner for v3.0.0-rc3 under those conditions.
show_banner() {
    (
        STUB_TTY="$1"; STUB_COLS="$2"
        banner_is_tty() { [[ "${STUB_TTY}" -eq 1 ]]; }
        banner_cols() { printf '%s' "${STUB_COLS}"; }
        LC_ALL=""; LC_CTYPE=""; LANG="$3"
        banner v3.0.0-rc3
    )
}
out="$(show_banner 1 120 en_US.UTF-8)"
has "banner: the art on a wide UTF-8 terminal" "███████████" "$out"
check "banner: the version is centred under the art" \
    "$(printf '%*s' $(( (BANNER_WIDTH - 10) / 2 )) '')v3.0.0-rc3" "$(grep -F 'v3.0.0-rc3' <<<"$out")"
check "banner: BANNER_WIDTH is the art's width" "${BANNER_WIDTH}" \
    "$(printf '%s\n' "$BANNER_ART" | LC_ALL=C.UTF-8 wc -L)"
out="$(show_banner 1 80 en_US.UTF-8)"
lacks "banner: no art on a terminal narrower than the art" "█" "$out"
has "banner: a title line instead" "Automatic Ripping Machine v3.0.0-rc3" "$out"
lacks "banner: no art without a UTF-8 locale" "█" "$(show_banner 1 120 C)"
out="$(show_banner 0 120 en_US.UTF-8)"
lacks "banner: no art when output is not a terminal" "█" "$out"
has "banner: the title line when output is not a terminal" "Automatic Ripping Machine v3.0.0-rc3" "$out"

# --- root refusal -------------------------------------------------------------
out="$( (current_uid() { echo 0; }; refuse_root) 2>&1 || true)"
has "root is refused with the reason" "do not run armctl as root" "$out"
rc=0; (current_uid() { echo 0; }; refuse_root) >/dev/null 2>&1 || rc=$?
check "root refusal exits 1" "1" "$rc"
rc=0; (current_uid() { echo 1000; }; refuse_root) >/dev/null 2>&1 || rc=$?
check "a normal user passes" "0" "$rc"

# --- settings -----------------------------------------------------------------
out="$( (unset ARM_DIR; armctl_settings) 2>&1 || true)"
has "missing ARM_DIR is explained" "ARM_DIR is not set" "$out"
out="$( (ARM_DIR="${TMPROOT}/ripper"; armctl_settings) 2>&1 || true)"
has "a folder not named arm is rejected" "must be named 'arm'" "$out"
new_install settings
check "state dir is under the arm folder" "${ARM_DIR}/.armctl" "${ARM_STATE_DIR}"
check "env file is in the state dir" "${ARM_DIR}/.armctl/.env" "${ENV_FILE}"
check "compose runs from the parent of arm" "${TMPROOT}/settings" "${ARM_COMPOSE_CWD}"
has "compose is told the project directory" "--project-directory ${TMPROOT}/settings" "${ARM_COMPOSE_CMD[*]}"
has "compose reads the template" "-f ${ARMCTL_RELEASE_DIR}/docker-compose.yml.example" "${ARM_COMPOSE_CMD[*]}"
has "compose reads the release overlay" "-f ${ARMCTL_RELEASE_DIR}/docker-compose.release.yml" "${ARM_COMPOSE_CMD[*]}"
joined="${ARM_COMPOSE_CMD[*]}"
has "compose reads the host overlay last" "-f ${ARM_DIR}/.armctl/host-overlay.yml" "${joined##*release.yml}"
use_env_file "${ARM_STATE_DIR}/.env.next"
has "use_env_file switches the env file compose reads" "--env-file ${ARM_STATE_DIR}/.env.next" "${ARM_COMPOSE_CMD[*]}"

# --- profile ------------------------------------------------------------------
new_install profile
printf 'ARMCTL_PROFILE=ripper-only\n' > "${ENV_FILE}"; load_profile
check "ripper-only profile sets RIPPER_ONLY" "1" "${RIPPER_ONLY}"
printf 'ARMCTL_PROFILE=full\n' > "${ENV_FILE}"; load_profile
check "full profile clears RIPPER_ONLY" "0" "${RIPPER_ONLY}"
: > "${ENV_FILE}"; load_profile
check "no saved profile means full" "full" "${PROFILE}"
out="$( (rm -f "${ENV_FILE}"; require_installed) 2>&1 || true)"
has "commands before install say what to run" "armctl install" "$out"

# --- images must be present after the pull ------------------------------------
# compose tolerates a failed pull for a service that has a build section, so
# armctl checks for itself before it touches the running stack.
images() {  # images <image that is missing, or empty>
    (
        new_install images
        missing_image="$1"
        compose() {
            case "$*" in
                "config --services") printf '%s\n' arm-db arm-backend ;;
                config) printf 'name: armv3\nservices:\n  arm-backend:\n    build:\n      context: /x\n    image: reg/arm-backend:v3.1.0\n  arm-db:\n    image: postgres:18\nvolumes:\n  arm-data: {}\n' ;;
            esac
        }
        docker() { [[ "$1 $2" == "image inspect" && "$3" != "${missing_image}" ]]; }
        UP_SERVICES=()
        verify_images_present
    )
}
rc=0; images "" >/dev/null 2>&1 || rc=$?
check "all images present: passes" "0" "$rc"
rc=0; out="$(images "reg/arm-backend:v3.1.0" 2>&1)" || rc=$?
check "a missing image stops the run" "1" "$rc"
has "the missing image is named" "arm-backend (reg/arm-backend:v3.1.0)" "$out"
has "the user is told nothing changed" "Nothing has been changed" "$out"
# During an upgrade compose reads the candidate .env.next; the hint names the
# live .env, the file the user can look at.
out="$( ( new_install images-next; use_env_file "${ARM_STATE_DIR}/.env.next"
          compose() { case "$*" in "config --services") echo arm-db ;; config) printf 'services:\n  arm-db:\n    image: postgres:18\n' ;; esac; }
          docker() { return 1; }; UP_SERVICES=(); verify_images_present ) 2>&1 || true)"
has "a missing image during an upgrade: the hint names the live .env" "ARM_IMAGE_TAG in ${TMPROOT}/images-next/arm/.armctl/.env," "$out"
lacks "a missing image during an upgrade: the hint does not name .env.next" ".env.next" "$out"

# --- up and down ordering -----------------------------------------------------
STEPS=(select_up_services pull_images verify_images_present guard_running_spawned refresh_arm_gpus refresh_ui_leaf backup_db apply_selinux_labels remove_spawned_containers remove_retired_services restart_ui_for_new_leaf respawn_rippers_if_needed wait_for_backend)
# run_cmd <install name> <FAIL_AT step or ''> <command> [args...]: run an
# armctl command with every step replaced by a recorder; print the order.
run_cmd() {
    (
        new_install "$1"; fail_at="$2"; shift 2
        log_file="${TMPROOT}/steps.log"; : > "${log_file}"
        for fn in "${STEPS[@]}"; do
            eval "${fn}() { echo ${fn} >> \"\${log_file}\"; if [[ \"\${fail_at}\" == ${fn} ]]; then exit 1; fi; }"
        done
        backend_started_at() { echo T1; }
        published_url() { :; }
        compose() { echo "compose $*" >> "${log_file}"; }
        HEALTH_RESULT="backend healthy"
        UP_SERVICES=()
        # A failing step calls `exit`, so run the command one subshell down and
        # record the flags from its EXIT trap.
        (
            trap 'echo "FORCE=${FORCE} NO_BACKUP=${NO_BACKUP}" >> "${log_file}"' EXIT
            "$@"
        ) >/dev/null 2>&1 || true
        tr '\n' ';' < "${log_file}"
    )
}
check "up: pull and verify come before anything changes" \
    "select_up_services;pull_images;verify_images_present;guard_running_spawned;refresh_arm_gpus;refresh_ui_leaf;backup_db;apply_selinux_labels;remove_spawned_containers;remove_retired_services;compose up -d --no-build;restart_ui_for_new_leaf;respawn_rippers_if_needed;wait_for_backend;FORCE=0 NO_BACKUP=0;" \
    "$(run_cmd up-ok '' cmd_up)"
check "up: a missing image stops before the guard, backup and removal" \
    "select_up_services;pull_images;verify_images_present;FORCE=0 NO_BACKUP=0;" \
    "$(run_cmd up-noimg verify_images_present cmd_up)"
check "up: active work stops before the backup and removal" \
    "select_up_services;pull_images;verify_images_present;guard_running_spawned;FORCE=0 NO_BACKUP=0;" \
    "$(run_cmd up-busy guard_running_spawned cmd_up)"
has "up: --force and --no-backup reach the library" "FORCE=1 NO_BACKUP=1;" "$(run_cmd up-flags '' cmd_up --force --no-backup)"
check "down: guard, then spawned containers, then the stack" \
    "guard_running_spawned;remove_spawned_containers;remove_retired_services;compose down;FORCE=0 NO_BACKUP=0;" \
    "$(run_cmd down-ok '' cmd_down)"
check "down: active work stops before anything is removed" \
    "guard_running_spawned;FORCE=0 NO_BACKUP=0;" \
    "$(run_cmd down-busy guard_running_spawned cmd_down)"
has "down: --force reaches the guard" "FORCE=1" "$(run_cmd down-force '' cmd_down --force)"
out="$( (new_install hints; guard_running_spawned() { echo "${ARM_HINT_FORCE_CMD}"; }; remove_spawned_containers() { :; }; remove_retired_services() { :; }; compose() { :; }; cmd_down) 2>&1)"
has "down: the refusal names armctl down --force" "armctl down --force" "$out"

# An upgrade that stopped between repointing `current` and replacing .env:
# `up` must not start the new release's template with the old image pins.
up_half() {
    (
        new_install "$1"
        ARMCTL_CMD="${ARM_DIR}/armctl"  # armctl_settings keeps the first value it saw in this process
        printf 'ARMCTL_PROFILE=full\nARM_IMAGE_TAG=v3.1.0\n' > "${ENV_FILE}"
        ln -sfn "releases/$2" "${ARM_STATE_DIR}/current"
        stack_up() { echo STARTED; }; finish_up() { :; }
        set +e
        ( set -e; cmd_up )
        echo "rc=$?"
        set -e
    ) 2>&1
}
out="$(up_half up-half v3.2.0)"
has "up: a half-switched install is refused" "rc=1" "$out"
lacks "up: a half-switched install starts nothing" "STARTED" "$out"
has "up: the refusal names the release in .env and the linked one" "names v3.1.0, but ${TMPROOT}/up-half/arm/.armctl/current points at v3.2.0" "$out"
has "up: the refusal names armctl upgrade --version <linked> as the repair" "Run '${TMPROOT}/up-half/arm/armctl upgrade --version v3.2.0'" "$out"
out="$(up_half up-agree v3.1.0)"
has "up: .env and current agreeing starts the stack" "STARTED" "$out"

# --- lock ---------------------------------------------------------------------
if command -v flock >/dev/null 2>&1; then
    out="$( (new_install lock; acquire_lock; (unset ARMCTL_LOCK_HELD; acquire_lock) 2>&1 || true) )"
    has "a second armctl run is refused" "another armctl command is already running" "$out"
    rc=0; (new_install lock2; acquire_lock; acquire_lock) >/dev/null 2>&1 || rc=$?
    check "the lock holder can re-enter" "0" "$rc"
else
    echo "skip - flock not available"
fi

# --- config: storage paths ----------------------------------------------------
for p in "/mnt/nas/raw" "/media/sam/My Passport/rips"; do
    rc=0; valid_storage_path "$p" || rc=$?
    check "storage path accepted: ${p}" "0" "$rc"
done
# shellcheck disable=SC2016 # literal $ in a rejected path is the case under test
for p in "relative/path" "/a:b" '/a"b' '/a$b' "/a#b" '/a\b' "/a'b"; do
    rc=0; valid_storage_path "$p" || rc=$?
    check "storage path rejected: ${p}" "1" "$rc"
done
new_install storage
check "storage: a flag wins" "/srv/rips" \
    "$(pick_storage "raw rips" "/srv/rips" ARM_HOST_RAW_PATH "${ARM_DIR}/raw" </dev/null)"
check "storage: no terminal takes the default" "${ARM_DIR}/raw" \
    "$(pick_storage "raw rips" "" ARM_HOST_RAW_PATH "${ARM_DIR}/raw" </dev/null)"
printf 'ARM_HOST_RAW_PATH=/mnt/saved\n' > "${ENV_FILE}"
check "storage: a saved answer becomes the default" "/mnt/saved" \
    "$(pick_storage "raw rips" "" ARM_HOST_RAW_PATH "${ARM_DIR}/raw" </dev/null)"
# shellcheck disable=SC2016 # the literal ${PWD} is what .env.example ships
printf 'ARM_HOST_RAW_PATH=${PWD}/arm/raw\n' > "${ENV_FILE}"
check "storage: the template's \${PWD} placeholder is not a saved answer" "${ARM_DIR}/raw" \
    "$(pick_storage "raw rips" "" ARM_HOST_RAW_PATH "${ARM_DIR}/raw" </dev/null)"
printf 'ARM_HOST_RAW_PATH=/mnt/a:b\n' > "${ENV_FILE}"
set +e; out="$( ( set -e; pick_storage "raw rips" "" ARM_HOST_RAW_PATH "${ARM_DIR}/raw" 2>"${TMPROOT}/pick.err" ) </dev/null )"; rc=$?; set -e
check "storage: an invalid saved path is not the default without a terminal" "${ARM_DIR}/raw" "$out"
check "storage: an invalid saved path does not stop the run" "0" "$rc"
has "storage: an invalid saved path is reported" "ignoring the saved ARM_HOST_RAW_PATH='/mnt/a:b'" "$(cat "${TMPROOT}/pick.err")"
set +e; out="$( ( set -e; pick_storage "raw rips" "not/absolute" ARM_HOST_RAW_PATH /x ) </dev/null 2>&1 )"; rc=$?; set -e
has "storage: a bad flag value is rejected" "must be a full path" "$out"
( prepare_storage "${ARM_DIR}/raw" )
check "storage: a folder inside arm is created setgid, group-writable" "2775" "$(stat -c '%a' "${ARM_DIR}/raw")"
( prepare_iso_library "${TMPROOT}/new-iso-library" )
check "storage: a missing ISO library is created" "yes" "$( [[ -d "${TMPROOT}/new-iso-library" ]] && echo yes || echo no )"
iso_ro="${TMPROOT}/iso-readonly"; mkdir -p "${iso_ro}"; chmod 555 "${iso_ro}"
rc=0; ( prepare_iso_library "${iso_ro}" ) >/dev/null 2>&1 || rc=$?
check "storage: a read-only ISO library is accepted" "0" "$rc"
ro="${TMPROOT}/readonly"; mkdir -p "$ro"; chmod 555 "$ro"
out="$( (prepare_storage "$ro") 2>&1 || true)"
has "storage: an unwritable folder is an error" "is not writable" "$out"
check "storage: a folder outside arm keeps its mode" "555" "$(stat -c '%a' "$ro")"

# --- config: staging folder ---------------------------------------------------
new_install staging
check "staging: no flag and no saved answer means the default (empty)" "" \
    "$(pick_storage "staging" "" ARM_HOST_STAGING_PATH "" </dev/null)"
check "staging: a flag wins" "/mnt/nas/staging" \
    "$(pick_storage "staging" "/mnt/nas/staging" ARM_HOST_STAGING_PATH "" </dev/null)"
# Enter at the prompt (under a pty, so pick_storage asks) keeps the empty default:
# the answer is empty, so the file holds only the exit status.
cat > "${TMPROOT}/pty-pick.sh" <<EOF
export ARMCTL_SOURCE_ONLY=1
source "${DEPLOY}/armctl.sh"
ARM_DIR="${ARM_DIR}"; armctl_settings
pick_storage "staging (empty = <raw>/.staging)" "" ARM_HOST_STAGING_PATH "" > "${TMPROOT}/pty-pick.out"
echo "rc=\$?" >> "${TMPROOT}/pty-pick.out"
EOF
if command -v script >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1; then
    printf '\r' | timeout 10 script -qec "bash ${TMPROOT}/pty-pick.sh" /dev/null >/dev/null 2>&1 || true
    check "staging: Enter at the prompt accepts the empty default" "rc=0" "$(cat "${TMPROOT}/pty-pick.out" 2>/dev/null)"
else
    echo "skip - staging: Enter at the prompt (needs util-linux script and timeout)"
fi
printf 'ARM_HOST_STAGING_PATH=/mnt/saved-staging\n' > "${ENV_FILE}"
check "staging: a saved answer becomes the default" "/mnt/saved-staging" \
    "$(pick_storage "staging" "" ARM_HOST_STAGING_PATH "" </dev/null)"
check "staging: offload without a staging folder is an error" "yes" \
    "$( (PROFILE=offload; STAGING_PATH=""; require_offload_staging) >/dev/null 2>&1 || echo yes )"
check "staging: offload with a staging folder is accepted" "ok" \
    "$( (PROFILE=offload; RAW_PATH=/mnt/r; STAGING_PATH=/mnt/nas/s; require_offload_staging; echo ok) 2>&1 )"
check "staging: offload with staging inside raw is an error" "yes" \
    "$( (PROFILE=offload; RAW_PATH=/mnt/r; STAGING_PATH=/mnt/r/stage; require_offload_staging) >/dev/null 2>&1 || echo yes )"
check "staging: offload with staging equal to raw is an error" "yes" \
    "$( (PROFILE=offload; RAW_PATH=/mnt/r/; STAGING_PATH=/mnt/r; require_offload_staging) >/dev/null 2>&1 || echo yes )"
check "staging: offload with staging beside raw is accepted" "ok" \
    "$( (PROFILE=offload; RAW_PATH=/mnt/r; STAGING_PATH=/mnt/r2; require_offload_staging; echo ok) 2>&1 )"
check "staging: a local profile may leave it empty" "ok" \
    "$( (PROFILE=full; STAGING_PATH=""; require_offload_staging; echo ok) 2>&1 )"

check "staging: unset, the host path is .staging inside raw" "/mnt/r/.staging" \
    "$(RAW_PATH=/mnt/r; STAGING_PATH=""; staging_host_path)"
check "staging: a chosen folder is the host path" "/mnt/nas/s" \
    "$(RAW_PATH=/mnt/r; STAGING_PATH=/mnt/nas/s; staging_host_path)"
RAW_PATH="${ARM_DIR}/raw"; STAGING_PATH=""
( prepare_storage "${RAW_PATH}"; prepare_staging )
check "staging: the default folder inside raw is left to the backend" "no" \
    "$( [[ -e "${RAW_PATH}/.staging" ]] && echo yes || echo no )"
STAGING_PATH="${TMPROOT}/staging-nas/s"
( prepare_staging )
check "staging: a chosen folder is created" "yes" "$( [[ -d "${STAGING_PATH}" ]] && echo yes || echo no )"
STAGING_PATH=""

# --- detect: network filesystem warning for raw ------------------------------
# stat is stubbed in a subshell to print the filesystem type under test.
raw_warn() {  # <fs type> [raw path]: stderr of warn_raw_network_fs, plus its rc
    ( FS_TYPE="$1"; stat() { printf '%s\n' "${FS_TYPE}"; }; warn_raw_network_fs "${2-${TMPROOT}}"; echo "rc=$?" ) 2>&1
}
for t in nfs nfs4 cifs smb2 smbfs fuse.sshfs 9p; do
    has "raw warning: ${t} warns" "is on a network filesystem (${t})" "$(raw_warn "$t")"
done
has "raw warning: it never refuses" "rc=0" "$(raw_warn nfs)"
lacks "raw warning: ext4 is silent" "WARNING\|!" "$(raw_warn ext4)"
check "raw warning: ext4 prints only the rc" "rc=0" "$(raw_warn ext4)"
check "raw warning: an unset raw path is silent" "rc=0" "$(raw_warn nfs "")"
check "fs_type_of: reads the nearest existing ancestor" "${TMPROOT}" \
    "$( stat() { [[ "$4" == "${TMPROOT}" ]] && printf '%s' "$4"; }; fs_type_of "${TMPROOT}/not/yet/created" )"
check "fs_type_of: a real folder has a type" "yes" "$( [[ -n "$(fs_type_of "${TMPROOT}")" ]] && echo yes || echo no )"
check "up: warns about a network raw folder and still goes on" "yes" \
    "$( (new_install upwarn; printf 'ARM_HOST_RAW_PATH=/mnt/nas/raw\n' >> "${ENV_FILE}"
        stat() { echo nfs; }; stack_up() { echo STARTED; }; finish_up() { :; }
        out="$(cmd_up 2>&1)"; [[ "${out}" == *"network filesystem (nfs)"* && "${out}" == *STARTED* ]] && echo yes ) )"

# --- config: profile ----------------------------------------------------------
new_install profile-choice; : > "${ENV_FILE}"
check "profile: a flag wins" "ripper-only" "$( (PROFILE_ARG=ripper-only; choose_profile >/dev/null </dev/null; echo "${PROFILE}") )"
check "profile: ripper-only sets RIPPER_ONLY" "1" "$( (PROFILE_ARG=ripper-only; choose_profile >/dev/null </dev/null; echo "${RIPPER_ONLY}") )"
check "profile: no terminal defaults to full" "full" "$( (PROFILE_ARG=""; choose_profile >/dev/null </dev/null; echo "${PROFILE}") )"
printf 'ARMCTL_PROFILE=offload\n' > "${ENV_FILE}"
check "profile: no terminal keeps the saved profile" "offload" "$( (PROFILE_ARG=""; choose_profile >/dev/null </dev/null; echo "${PROFILE}") )"
printf 'ARMCTL_PROFILE=everything\n' > "${ENV_FILE}"
set +e; out="$( ( set -e; PROFILE_ARG=""; choose_profile >/dev/null 2>"${TMPROOT}/profile.err"; echo "${PROFILE}" ) </dev/null )"; rc=$?; set -e
check "profile: an invalid saved profile falls back to full without a terminal" "full" "$out"
check "profile: an invalid saved profile does not stop the run" "0" "$rc"
has "profile: an invalid saved profile is reported" "ignoring the saved ARMCTL_PROFILE 'everything'" "$(cat "${TMPROOT}/profile.err")"
set +e; out="$( ( set -e; PROFILE_ARG=everything; choose_profile ) </dev/null 2>&1 )"; set -e
has "profile: an unknown profile is rejected" "must be full, ripper-only or offload" "$out"

# --- config: host overlay (a path with spaces) --------------------------------
new_install overlay
PROFILE=full; RAW_PATH="/media/sam/My Passport/rips"; MEDIA_PATH="/mnt/nas/media"; write_host_overlay
ov="$(cat "${HOST_OVERLAY}")"
has "overlay quotes a path with spaces" '      - "/media/sam/My Passport/rips:/raw"' "$ov"
has "overlay mounts the media folder" '      - "/mnt/nas/media:/media"' "$ov"
lacks "overlay: no published port without offload" "ports:" "$ov"
lacks "overlay: no staging mount when staging is unset" "/staging" "$ov"
STAGING_PATH="/mnt/nas/arm staging"; write_host_overlay
has "overlay: a staging folder is mounted at /staging" '      - "/mnt/nas/arm staging:/staging"' "$(cat "${HOST_OVERLAY}")"
STAGING_PATH=""; write_host_overlay
lacks "overlay: clearing staging removes the mount" "/staging" "$(cat "${HOST_OVERLAY}")"
PROFILE=offload; REMOTE_BACKEND_URL="https://192.168.0.68:8080"; write_host_overlay
ov="$(cat "${HOST_OVERLAY}")"
has "overlay: offload publishes the callback port" '      - "8080:8443"' "$ov"
has "overlay: offload mounts the ssh folder read-only" "      - \"${ARM_DIR}/ssh:/home/arm/.ssh:ro\"" "$ov"
check "overlay: one ports key after a re-run" "1" "$(grep -c '^    ports:$' "${HOST_OVERLAY}")"

# --- config: .env -------------------------------------------------------------
REL="${TMPROOT}/rel"; mkdir -p "${REL}"; cp "${DEPLOY}/../.env.example" "${REL}/.env.example"
# env_case <install name> <profile> [keep]: run write_env; print the .env.
# `keep` re-runs on the existing .env instead of starting fresh.
env_case() {
    (
        # Not new_install: that would overwrite the .env a `keep` run re-uses.
        ARM_DIR="${TMPROOT}/$1/arm"; mkdir -p "${ARM_DIR}/.armctl"; armctl_settings
        if [[ "${3:-}" != keep ]]; then rm -f "${ENV_FILE}"; fi
        ARMCTL_RELEASE_DIR="${REL}"
        PROFILE="$2"; RIPPER_ONLY=0
        if [[ "$2" == ripper-only ]]; then RIPPER_ONLY=1; fi
        RAW_PATH="/r"; MEDIA_PATH="/m"; ISO_PATH="/i"; STAGING_PATH="${ENV_STAGING:-}"; ARM_IMAGE_TAG_DEFAULT="v3.1.0"; IMAGE_PREFIX_ARG=""
        REMOTE_DOCKER_HOST="ssh://sam@192.168.0.92"; REMOTE_BACKEND_URL="https://192.168.0.68:8080"
        REMOTE_TRANSCODE_PUID=1001; REMOTE_TRANSCODE_PGID=1000
        REMOTE_GPUS='[{"vendor":"nvenc","device_path":"nvidia://0","encoder_kinds":[]}]'; REMOTE_RENDER_GID=""
        # A GPU is present, so ripper-only's empty list proves RIPPER_ONLY is honoured.
        detect_gpus() { printf '[{"vendor":"nvenc","device_path":"nvidia://0","encoder_kinds":[]}]'; }
        detect_render_gid() { echo 993; }
        detect_cdrom_gid() { printf 24; }
        DETECTED_GPUS_SET=0
        write_env >/dev/null
        cat "${ENV_FILE}"
        stat -c 'MODE=%a' "${ENV_FILE}"
    )
}
e="$(env_case env-full full)"
lacks "env: placeholders are replaced by generated secrets" "change-me" "$e"
has "env: readable by the owner only" "MODE=600" "$e"
has "env: profile is recorded" "ARMCTL_PROFILE=full" "$e"
has "env: full box is transcode-capable" "ARM_TRANSCODE_CAPABLE=true" "$e"
has "env: raw path is absolute" "ARM_HOST_RAW_PATH=/r" "$e"
lacks "env: no staging key without a staging folder" "ARM_HOST_STAGING_PATH=" "$(grep -v '^#' <<<"$e")"
has "env: a staging folder is written" "ARM_HOST_STAGING_PATH=/mnt/s" "$(ENV_STAGING=/mnt/s env_case env-staging full)"
lacks "env: clearing staging removes the key on a re-run" "ARM_HOST_STAGING_PATH=" "$(grep -v '^#' <<<"$(env_case env-staging full keep)")"
has "env: ISO library path is absolute" "ARM_HOST_ISO_LIBRARY_PATH=/i" "$e"
has "env: logs path is absolute" "ARM_HOST_LOGS_PATH=${TMPROOT}/env-full/arm/logs" "$e"
has "env: certs path is the local folder" "ARM_HOST_CERTS_PATH=${TMPROOT}/env-full/arm/certs" "$e"
# shellcheck disable=SC2016 # the literal ${PWD} is what must be absent
lacks "env: no \${PWD} paths remain" 'ARM_HOST_RAW_PATH=${PWD}' "$e"
has "env: release tag is pinned" "ARM_IMAGE_TAG=v3.1.0" "$e"
has "env: ripper image is pinned" "ARM_RIPPER_IMAGE=docker.io/automaticrippingmachine/arm-ripper:v3.1.0" "$e"
has "env: base transcode image is pinned" "ARM_TRANSCODE_IMAGE=docker.io/automaticrippingmachine/arm-transcode:v3.1.0" "$e"
has "env: intel variant is pinned" "ARM_TRANSCODE_IMAGE_QSV=docker.io/automaticrippingmachine/arm-transcode:v3.1.0-intel" "$e"
has "env: amd variant is pinned" "ARM_TRANSCODE_IMAGE_VAAPI=docker.io/automaticrippingmachine/arm-transcode:v3.1.0-amd" "$e"
has "env: UI origin is allowed" "ARM_ALLOWED_ORIGINS=https://localhost:8081" "$e"
has "env: cdrom gid is detected" "CDROM_GID=24" "$e"
has "env: render gid is detected" "ARM_RENDER_GID=993" "$e"
has "env: a full box records the detected GPUs" 'ARM_GPUS=[{"vendor":"nvenc"' "$e"
lacks "env: no offload keys on a full box" "ARM_TRANSCODE_DOCKER_HOST=" "$(grep -v '^#' <<<"$e")"

e="$(env_case env-ripper ripper-only)"
has "env: ripper-only is not transcode-capable" "ARM_TRANSCODE_CAPABLE=false" "$e"
has "env: ripper-only records no GPUs" "ARM_GPUS=[]" "$e"

e="$(env_case env-offload offload)"
has "env: offload records the remote daemon" "ARM_TRANSCODE_DOCKER_HOST=ssh://sam@192.168.0.92" "$e"
has "env: offload points transcoder certs at the remote path" "ARM_HOST_CERTS_PATH=/home/sam/.arm/certs" "$e"
has "env: offload keeps rippers on the local certs" "ARM_RIPPER_CERTS_PATH=${TMPROOT}/env-offload/arm/certs" "$e"
has "env: offload records the remote GPUs" 'ARM_GPUS=[{"vendor":"nvenc"' "$e"

e="$(env_case env-rerun full)"
pw_before="$(grep '^POSTGRES_PASSWORD=' <<<"$e")"
token_before="$(grep '^ARM_SERVICE_TOKEN=' <<<"$e")"
echo 'NEW_SETTING=7' >> "${REL}/.env.example"
e="$(env_case env-rerun full keep)"
check "env: a re-run keeps the database password" "$pw_before" "$(grep '^POSTGRES_PASSWORD=' <<<"$e")"
check "env: a re-run keeps the service token" "$token_before" "$(grep '^ARM_SERVICE_TOKEN=' <<<"$e")"
lacks "env: the service token is generated" "change-me" "$token_before"
has "env: a re-run adds settings the new release introduced" "NEW_SETTING=7" "$e"
env_case env-switch offload >/dev/null
e="$(env_case env-switch full keep)"
lacks "env: leaving the offload profile removes its keys" "ARM_TRANSCODE_DOCKER_HOST=" "$(grep -v '^#' <<<"$e")"
lacks "env: leaving the offload profile removes the ripper certs override" "ARM_RIPPER_CERTS_PATH=" "$(grep -v '^#' <<<"$e")"

e="$(env_case env-owner full)"
has "env: a fresh install records the installing user" "PUID=$(id -u)" "$e"
env_owner="${TMPROOT}/env-owner/arm/.armctl/.env"
env_set PUID 1500 "${env_owner}"; env_set PGID 1600 "${env_owner}"
e="$(env_case env-owner full keep)"
has "env: a re-run keeps a PUID the user set" "PUID=1500" "$e"
has "env: a re-run keeps a PGID the user set" "PGID=1600" "$e"

pin="${TMPROOT}/pin.env"; printf 'ARM_IMAGE_PREFIX=ghcr.io/fork\nARM_IMAGE_TAG=v3.0.0\n' > "$pin"
( IMAGE_PREFIX_ARG=""; write_image_pins v3.2.0 "$pin" )
has "pins: an existing prefix is kept across an upgrade" "ARM_RIPPER_IMAGE=ghcr.io/fork/arm-ripper:v3.2.0" "$(cat "$pin")"

pin="${TMPROOT}/pin-override.env"; : > "$pin"
( IMAGE_PREFIX_ARG=""; write_image_pins v3.0.0 "$pin" )
env_set ARM_TRANSCODE_IMAGE_QSV "myregistry/arm-transcode:custom-intel" "$pin"
out="$( IMAGE_PREFIX_ARG=""; write_image_pins v3.2.0 "$pin" 2>&1 )"
has "pins: a hand-set image is kept across an upgrade" "ARM_TRANSCODE_IMAGE_QSV=myregistry/arm-transcode:custom-intel" "$(cat "$pin")"
has "pins: a kept image is reported" "ARM_TRANSCODE_IMAGE_QSV" "$out"
has "pins: the images armctl set still move" "ARM_TRANSCODE_IMAGE_VAAPI=docker.io/automaticrippingmachine/arm-transcode:v3.2.0-amd" "$(cat "$pin")"
( IMAGE_PREFIX_ARG="ghcr.io/fork"; write_image_pins v3.2.0 "$pin" >/dev/null 2>&1 )
has "pins: a new prefix moves the images armctl set" "ARM_RIPPER_IMAGE=ghcr.io/fork/arm-ripper:v3.2.0" "$(cat "$pin")"
has "pins: a new prefix keeps a hand-set image" "ARM_TRANSCODE_IMAGE_QSV=myregistry/arm-transcode:custom-intel" "$(cat "$pin")"

# --- GPUs set by hand ---------------------------------------------------------
gpu_env="${TMPROOT}/gpu-manual.env"
printf 'ARM_GPUS_MANUAL=true\nARM_GPUS=[{"vendor":"qsv","device_path":"/dev/dri/renderD129","encoder_kinds":[]}]\n' > "${gpu_env}"
out="$( ENV_FILE="${gpu_env}"; RIPPER_ONLY=0; DETECTED_GPUS_SET=0
        detect_gpus() { printf '[{"vendor":"nvenc","device_path":"nvidia://0","encoder_kinds":[]}]'; }
        refresh_arm_gpus; detect_gpus_once; printf 'DETECTED=%s\n' "${DETECTED_GPUS}" )"
has "gpus: a hand-set list survives a refresh" 'ARM_GPUS=[{"vendor":"qsv","device_path":"/dev/dri/renderD129"' "$(cat "${gpu_env}")"
has "gpus: the refresh says it kept the list" "ARM_GPUS_MANUAL" "$out"
has "gpus: image selection follows the hand-set list" 'DETECTED=[{"vendor":"qsv"' "$out"

# A changed, previously non-empty list needs the stale rows deleted to re-seed.
gpu_changed='[{"vendor":"nvenc","device_path":"nvidia://0","encoder_kinds":[]}]'
gpu_refresh() {  # gpu_refresh <initial ARM_GPUS value>
    gpu_env="${TMPROOT}/gpu-reseed.env"
    printf 'ARM_GPUS=%s\n' "$1" > "${gpu_env}"
    ( ENV_FILE="${gpu_env}"; RIPPER_ONLY=0; DETECTED_GPUS_SET=0
      detect_gpus() { printf '%s' "${gpu_changed}"; }
      refresh_arm_gpus ) 2>&1
}
out="$(gpu_refresh '[{"vendor":"qsv","device_path":"/dev/dri/renderD128","encoder_kinds":[]}]')"
has "gpus: a changed list says how to re-seed" "delete the rows in Settings > GPUs" "$out"
out="$(gpu_refresh "${gpu_changed}")"
lacks "gpus: an unchanged list stays quiet" "delete the rows in Settings > GPUs" "$out"
gpu_changed='[{"vendor":"nvenc","device_path":"nvidia://1","encoder_kinds":[]},{"vendor":"nvenc","device_path":"nvidia://0","encoder_kinds":[]}]'
out="$(gpu_refresh '[{"vendor":"nvenc","device_path":"nvidia://0","encoder_kinds":["h265"]},{"vendor":"nvenc","device_path":"nvidia://1","encoder_kinds":[]}]')"
lacks "gpus: a reordered list with other encoder hints stays quiet" "delete the rows in Settings > GPUs" "$out"
out="$(gpu_refresh '[{"vendor":"nvenc","device_path":"nvidia://0","encoder_kinds":[]}]')"
has "gpus: an added GPU says how to re-seed" "delete the rows in Settings > GPUs" "$out"
out="$(gpu_refresh '[]')"
lacks "gpus: a first detection stays quiet" "delete the rows in Settings > GPUs" "$out"
out="$( (write_image_pins "" "$pin") 2>&1 || true)"
has "pins: an empty version is refused" "no release version" "$out"

# --- docker diagnosis ---------------------------------------------------------
# dstate <stub code>: run docker_state with `command -v docker` succeeding and
# `docker` replaced by the given stub body.
dstate() {
    (
        command() { if [[ "$1" == -v && "$2" == docker ]]; then return 0; fi; builtin command "$@"; }
        eval "docker() { $1; }"
        docker_state
    )
}
check "docker: not installed" "missing" \
    "$( (command() { if [[ "$1" == -v && "$2" == docker ]]; then return 1; fi; builtin command "$@"; }; docker_state) )"
# shellcheck disable=SC2016 # the stub body is evaluated later, single quotes are intended
check "docker: too old" "old:20.10.24" \
    "$(dstate 'case "$1" in --version) echo "Docker version 20.10.24+dfsg1, build 297e128" ;; esac')"
# shellcheck disable=SC2016 # the stub body is evaluated later, single quotes are intended
check "docker: no compose plugin" "no-compose" \
    "$(dstate 'case "$1" in --version) echo "Docker version 27.3.1, build ce12230" ;; compose) return 1 ;; esac')"
# shellcheck disable=SC2016 # the stub body is evaluated later, single quotes are intended
check "docker: daemon not running" "daemon-down" \
    "$(dstate 'case "$1" in --version) echo "Docker version 27.3.1, build x" ;; compose) return 0 ;; info) echo "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?" >&2; return 1 ;; esac')"
# shellcheck disable=SC2016 # the stub body is evaluated later, single quotes are intended
check "docker: session lacks the docker group" "no-group" \
    "$(dstate 'case "$1" in --version) echo "Docker version 27.3.1, build x" ;; compose) return 0 ;; info) echo "permission denied while trying to connect to the Docker daemon socket" >&2; return 1 ;; esac')"
# shellcheck disable=SC2016 # the stub body is evaluated later, single quotes are intended
check "docker: ready" "ok" \
    "$(dstate 'case "$1" in --version) echo "Docker version 27.3.1, build x" ;; *) return 0 ;; esac')"

osr="${TMPROOT}/os-release"
printf 'ID=debian\nVERSION_CODENAME=trixie\n' > "$osr"
check "os: debian" "debian" "$(OS_RELEASE_FILE="$osr" os_family)"
check "os: codename" "trixie" "$(OS_RELEASE_FILE="$osr" os_codename)"
printf 'ID=ubuntu\nVERSION_CODENAME=noble\n' > "$osr"
check "os: ubuntu" "ubuntu" "$(OS_RELEASE_FILE="$osr" os_family)"
printf 'ID=linuxmint\nID_LIKE="ubuntu debian"\n' > "$osr"
check "os: a derivative is not automated" "other" "$(OS_RELEASE_FILE="$osr" os_family)"
check "os: no os-release file" "other" "$(OS_RELEASE_FILE="${TMPROOT}/absent" os_family)"

# --- docker group restart -----------------------------------------------------
# regroup <ARMCTL_SG_REEXEC value> <sg available: yes|no>
regroup() {
    (
        new_install regroup
        ARMCTL_ARGV=(up --force); ARMCTL_SG_REEXEC="$1"
        me="$(id -un)"
        getent() { echo "docker:x:998:someone,${me}"; }
        if [[ "$2" == yes ]]; then
            command() { if [[ "$1" == -v && "$2" == sg ]]; then return 0; fi; builtin command "$@"; }
            sg() { return 0; }
        else
            command() { if [[ "$1" == -v && "$2" == sg ]]; then return 1; fi; builtin command "$@"; }
        fi
        run_sg_exec() { echo "EXEC $1"; exit 0; }
        reexec_under_docker_group
    )
}
out="$(regroup "" yes 2>&1)"
has "regroup: restarts the same command under the docker group" "EXEC ARMCTL_SG_REEXEC=1 " "$out"
has "regroup: the restart carries the original arguments" "armctl up --force" "$out"
rc=0; out="$(regroup 1 yes 2>&1)" || rc=$?
check "regroup: never restarts twice" "1" "$rc"
lacks "regroup: a second attempt does not exec" "EXEC" "$out"
has "regroup: a second attempt asks for a new login" "Log out and back in" "$out"
rc=0; out="$(regroup "" no 2>&1)" || rc=$?
check "regroup: without sg it stops" "1" "$rc"
has "regroup: without sg it names the command to run after login" "armctl up --force" "$out"

# --- ensure_docker ------------------------------------------------------------
# edocker <first state> <os id> <ARMCTL_ASSUME>
edocker() {
    (
        new_install edocker
        statefile="${TMPROOT}/dstate"; echo "$1" > "${statefile}"
        printf 'ID=%s\nVERSION_CODENAME=trixie\n' "$2" > "${TMPROOT}/osr"; OS_RELEASE_FILE="${TMPROOT}/osr"
        ARMCTL_ASSUME="$3"; SKIPPED=()
        docker_state() { cat "${statefile}"; }
        docker_apt_install() { echo "APT $1"; echo ok > "${statefile}"; }
        ensure_docker </dev/null
    )
}
out="$(edocker ok debian ask 2>&1)"
has "ensure_docker: nothing to do when ready" "Docker is ready" "$out"
out="$(edocker missing debian yes 2>&1)"
has "ensure_docker: installs on debian with consent" "APT debian" "$out"
has "ensure_docker: ready after the install" "Docker is ready" "$out"
rc=0; out="$(edocker missing debian ask 2>&1)" || rc=$?
check "ensure_docker: no terminal and no --yes stops" "1" "$rc"
lacks "ensure_docker: nothing is installed without consent" "APT" "$out"
has "ensure_docker: the docs are linked" "docs.docker.com/engine/install" "$out"
rc=0; out="$(edocker old:20.10.24 fedora yes 2>&1)" || rc=$?
check "ensure_docker: another distro stops even with --yes" "1" "$rc"
lacks "ensure_docker: another distro is never automated" "APT" "$out"
has "ensure_docker: another distro gets the docs link" "docs.docker.com/engine/install" "$out"
has "ensure_docker: the reason is stated" "too old" "$out"
# A service that was just started can take a moment to accept connections.
# edocker_seq <states, one per docker_state call>
edocker_seq() {
    (
        new_install edocker-seq
        printf '%s\n' "$@" > "${TMPROOT}/dstates"
        ARMCTL_ASSUME=yes; SKIPPED=()
        docker_state() { local first; first="$(head -n 1 "${TMPROOT}/dstates")"; if [[ "$(wc -l < "${TMPROOT}/dstates")" -gt 1 ]]; then sed -i 1d "${TMPROOT}/dstates"; fi; printf '%s' "${first}"; }
        sudo() { echo "SUDO $*"; }
        sleep() { echo SLEEP; }
        set +e
        ( set -e; ensure_docker ) </dev/null
        echo "rc=$?"
        set -e
    ) 2>&1
}
out="$(edocker_seq daemon-down daemon-down daemon-down ok)"
has "ensure_docker: a started service is asked again until it answers" "Docker is ready" "$out"
has "ensure_docker: the retry exits 0" "rc=0" "$out"
out="$(edocker_seq daemon-down daemon-down)"
has "ensure_docker: the retries are bounded" "Docker is still not usable (daemon-down)" "$out"
check "ensure_docker: at most three waits" "3" "$(grep -c '^SLEEP' <<<"$out")"

# --- PATH link ----------------------------------------------------------------
# plink <case name> <PATH has ~/.local/bin: yes|no> <ARMCTL_ASSUME> [pre-existing: foreign|own]
plink() {
    (
        new_install "plink-$1"
        ARMCTL_CMD="${ARM_DIR}/armctl"  # armctl_settings keeps the first value it saw in this process
        HOME="${TMPROOT}/plink-$1/home"; mkdir -p "${HOME}/.local/bin"
        ARMCTL_SYSTEM_BIN="${TMPROOT}/plink-$1/sysbin"; mkdir -p "${ARMCTL_SYSTEM_BIN}"
        printf '#!/bin/sh\n' > "${ARM_DIR}/armctl"
        if [[ "$2" == yes ]]; then PATH="${HOME}/.local/bin:${PATH}"; dest="${HOME}/.local/bin/armctl"; else dest="${ARMCTL_SYSTEM_BIN}/armctl"; fi
        case "${4:-}" in
            foreign) echo other > "${dest}" ;;
            own)     ln -s "${ARM_DIR}/armctl" "${dest}" ;;
        esac
        ARMCTL_ASSUME="$3"; SKIPPED=()
        sudo() { if [[ "${PLINK_SUDO_FAILS:-}" == 1 ]]; then return 1; fi; "$@"; }
        if [[ "${PLINK_LN_FAILS:-}" == 1 ]]; then chmod 555 "$(dirname "${dest}")"; fi
        link_armctl </dev/null >/dev/null 2>&1
        if [[ -L "${dest}" ]]; then echo "LINK=$(readlink "${dest}")"; else echo "LINK=none"; fi
        echo "CMD=${ARMCTL_CMD}"
        echo "SKIPPED=${SKIPPED[*]:-}"
        if [[ -f "${dest}" && ! -L "${dest}" ]]; then echo "FOREIGN=$(cat "${dest}")"; fi
    )
}
out="$(plink local yes ask)"
has "path link: ~/.local/bin on the PATH gets the link, no sudo, no question" "LINK=${TMPROOT}/plink-local/arm/armctl" "$out"
has "path link: the short command is advertised" "CMD=armctl" "$out"
out="$(plink local-no yes no)"
has "path link: --no-host-changes makes no ~/.local/bin link" "LINK=none" "$out"
has "path link: --no-host-changes records the skip" "SKIPPED=armctl on the PATH (declined by --no-host-changes)" "$out"
out="$(plink sys-yes no yes)"
has "path link: the system folder is used with consent" "LINK=${TMPROOT}/plink-sys-yes/arm/armctl" "$out"
out="$(plink sys-ask no ask)"
has "path link: no terminal skips the sudo link" "LINK=none" "$out"
has "path link: the full path is advertised when skipped" "CMD=${TMPROOT}/plink-sys-ask/arm/armctl" "$out"
has "path link: the skip is recorded" "armctl on the PATH" "$out"
out="$(plink foreign yes ask foreign)"
has "path link: a file we did not create is left alone" "FOREIGN=other" "$out"
has "path link: the full path is advertised when blocked" "CMD=${TMPROOT}/plink-foreign/arm/armctl" "$out"
out="$(plink own yes ask own)"
has "path link: our own link is kept" "CMD=armctl" "$out"
out="$(PLINK_SUDO_FAILS=1 plink sudofail no yes)"
has "path link: a failed sudo link makes no link" "LINK=none" "$out"
has "path link: a failed sudo link keeps the full path" "CMD=${TMPROOT}/plink-sudofail/arm/armctl" "$out"
has "path link: a failed sudo link is recorded" "could not create" "$out"
out="$(PLINK_LN_FAILS=1 plink lnfail yes ask)"
has "path link: a failed ln makes no link" "LINK=none" "$out"
has "path link: a failed ln keeps the full path" "CMD=${TMPROOT}/plink-lnfail/arm/armctl" "$out"
has "path link: a failed ln is recorded" "could not create" "$out"
chmod -R u+w "${TMPROOT}/plink-lnfail" 2>/dev/null || true

# --- certificate folders in .env ------------------------------------------------
# certs_install <name>: an install folder with a real CA and backend certificate.
certs_install() {
    new_install "$1"
    mkdir -p "${ARM_DIR}/certs"
    ARM_CERTS_DIR="${ARM_DIR}/certs"
    ensure_ca >/dev/null
    make_leaf arm-backend >/dev/null
}
certs_install certs-ok
good="${ARM_DIR}/certs"
check "certs: a folder with the CA that signed the backend certificate has no problem" "" "$(certs_dir_problem "${good}")"
has "certs: a missing folder is named" "does not exist" "$(certs_dir_problem "${TMPROOT}/nowhere")"
mkdir -p "${TMPROOT}/empty-certs"
has "certs: a folder without arm-ca.crt is named" "has no arm-ca.crt" "$(certs_dir_problem "${TMPROOT}/empty-certs")"
certs_install certs-other
other="${ARM_DIR}/certs"
mkdir -p "${TMPROOT}/mixed"; cp "${good}/arm-backend.crt" "${TMPROOT}/mixed/"; cp "${other}/arm-ca.crt" "${TMPROOT}/mixed/"
has "certs: a CA that did not sign the backend certificate is named" "did not sign" "$(certs_dir_problem "${TMPROOT}/mixed")"

# certs_check <install> <profile> <host path> <ripper path>: certs_env_problems for an .env with those paths.
certs_check() {
    (
        new_install "$1"; PROFILE="$2"
        env_set ARM_HOST_CERTS_PATH "$3"
        if [[ -n "${4:-}" ]]; then env_set ARM_RIPPER_CERTS_PATH "$4"; fi
        certs_env_problems
    )
}
check "certs: a local install on its own folder is clean" "" "$(certs_check certs-c1 full "${good}")"
has "certs: another stack's CA on a local install is named" "did not sign" "$(certs_check certs-c2 full "${TMPROOT}/mixed")"
has "certs: differing ripper and transcoder folders are flagged" "must be the same folder" "$(certs_check certs-c3 full "${good}" "${other}")"
check "certs: offload leaves the remote transcoder folder to its own check" "" "$(certs_check certs-c4 offload /remote/certs "${good}")"
has "certs: offload still needs the local ripper folder to hold the CA" "does not exist" "$(certs_check certs-c5 offload /remote/certs /nowhere)"
has "certs: offload without a ripper folder is named" "ARM_RIPPER_CERTS_PATH is not set" "$(certs_check certs-c6 offload /remote/certs)"

# reconcile_certs_env <install> <profile> <host path> <assume> <tty 0|1> <keep? answer y|n>
certs_reconcile() {
    (
        new_install "$1"; PROFILE="$2"; ARMCTL_ASSUME="$4"; SKIPPED=()
        env_set ARM_HOST_CERTS_PATH "$3"
        local tty="$5" keep="$6"
        stdin_is_tty() { [[ "${tty}" -eq 1 ]]; }
        confirm() { [[ "${keep}" == y ]]; }
        reconcile_certs_env >/dev/null
        echo "KEEP=${KEEP_CERTS_ENV} SKIPPED=${#SKIPPED[@]}"
    )
}
check "certs: an .env on this install's folder asks nothing" "KEEP=0 SKIPPED=0" "$(new_install certs-r0 >/dev/null; certs_reconcile certs-r0 full "${TMPROOT}/certs-r0/arm/certs" ask 1 y)"
check "certs: unattended, a wrong folder is fixed" "KEEP=0 SKIPPED=0" "$(certs_reconcile certs-r1 full /other/certs ask 0 n)"
check "certs: --yes fixes a wrong folder without asking" "KEEP=0 SKIPPED=0" "$(certs_reconcile certs-r2 full /other/certs yes 1 y)"
check "certs: a terminal can choose to keep the wrong folder" "KEEP=1 SKIPPED=1" "$(certs_reconcile certs-r3 full /other/certs ask 1 y)"
check "certs: a terminal that declines keeping fixes the folder" "KEEP=0 SKIPPED=0" "$(certs_reconcile certs-r4 full /other/certs ask 1 n)"
# certs_stale_ripper <install>: certs_env_stale for an .env whose transcoder folder is this install's and whose ripper folder is another's.
certs_stale_ripper() {
    ( new_install "$1"; PROFILE=full; env_set ARM_HOST_CERTS_PATH "${TMPROOT}/$1/arm/certs"; env_set ARM_RIPPER_CERTS_PATH /other/certs
      certs_env_stale )
}
check "certs: a stale ripper folder alone is named" "ARM_RIPPER_CERTS_PATH=/other/certs" "$(certs_stale_ripper certs-r5)"

# A re-run on an .env from another stack: write_env points both settings at this install.
certs_rewrite() {
    ( new_install "$1"; env_set ARM_HOST_CERTS_PATH /other/certs; env_set ARM_RIPPER_CERTS_PATH /other/certs
      PROFILE=full; KEEP_CERTS_ENV="${2:-0}"; write_certs_env; cat "${ENV_FILE}" )
}
has "certs: a re-run repoints the transcoder folder" "ARM_HOST_CERTS_PATH=${TMPROOT}/certs-w1/arm/certs" "$(certs_rewrite certs-w1)"
lacks "certs: a re-run drops the ripper override on a local install" "ARM_RIPPER_CERTS_PATH" "$(certs_rewrite certs-w1)"
has "certs: a kept .env is left alone" "ARM_HOST_CERTS_PATH=/other/certs" "$(certs_rewrite certs-w2 1)"

# verify_certs_env stops the install on a bad folder, warns when the user kept it.
verify_case() {
    ( new_install "$1"; PROFILE=full; KEEP_CERTS_ENV="$3"; env_set ARM_HOST_CERTS_PATH "$2"
      set +e; ( verify_certs_env ) 2>&1; echo "rc=$?" )
}
has "certs: verify passes on this install's folder" "rc=0" "$(verify_case certs-v1 "${good}" 0)"
has "certs: verify stops on a CA that did not sign" "rc=1" "$(verify_case certs-v2 "${TMPROOT}/mixed" 0)"
has "certs: verify names the problem" "did not sign" "$(verify_case certs-v2 "${TMPROOT}/mixed" 0)"
has "certs: a kept folder only warns" "rc=0" "$(verify_case certs-v3 "${TMPROOT}/mixed" 1)"

# --- install flow -------------------------------------------------------------
echo v3.1.0 > "${REL}/VERSION"
FLOW_STEPS=(ensure_docker refuse_second_stack acquire_lock ensure_layout choose_storage ensure_ca reconcile_certs_env verify_certs_env write_host_overlay ensure_nvidia_container_toolkit install_udev_rule link_armctl stack_up finish_up offload_completion_report)
# flow <install name> [install args...]: run cmd_install with every stage
# replaced by a recorder; print the order, then the parsed answers.
flow() {
    (
        ARM_DIR="${TMPROOT}/$1/arm"; mkdir -p "${ARM_DIR}/.armctl"; armctl_settings; rm -f "${ENV_FILE}"
        shift
        ARMCTL_RELEASE_DIR="${REL}"
        log_file="${TMPROOT}/flow.log"; : > "${log_file}"
        for fn in "${FLOW_STEPS[@]}"; do
            eval "${fn}() { echo ${fn} >> \"\${log_file}\"; }"
        done
        choose_profile() { PROFILE="${PROFILE_ARG:-full}"; echo "choose_profile ${PROFILE}" >> "${log_file}"; }
        setup_remote_offload() { REMOTE_BACKEND_SAN="192.168.0.68"; echo setup_remote_offload >> "${log_file}"; }
        write_env() { echo write_env >> "${log_file}"; if [[ "${PROFILE}" == offload ]]; then echo 'ARM_TRANSCODE_DOCKER_HOST=ssh://sam@h' > "${ENV_FILE}"; else : > "${ENV_FILE}"; fi; }
        make_leaf() { echo "make_leaf $*" >> "${log_file}"; }
        banner() { echo "banner $*" >> "${log_file}"; }
        offload_remote_run_init() { :; }
        hostname() { echo testhost; }
        ARMCTL_ARGV=(install "$@")
        # Standalone, with errexit on: errexit is ignored in any conditional
        # context, which would hide a failing stage.
        set +e
        ( set -e; cmd_install "$@"; echo "ASSUME=${ARMCTL_ASSUME} RAW=${RAW_ARG} MEDIA=${MEDIA_ARG} ISO=${ISO_ARG} STAGING=${STAGING_ARG} PREFIX=${IMAGE_PREFIX_ARG} TAG=${ARM_IMAGE_TAG_DEFAULT}" >> "${log_file}"; echo "ARGV=${ARMCTL_ARGV[*]}" >> "${log_file}" ) </dev/null >"${TMPROOT}/flow.out" 2>&1
        echo "rc=$?" >> "${log_file}"
        set -e
        tr '\n' ';' < "${log_file}"
    )
}
check "install: full box runs every stage in order" \
    "banner v3.1.0;choose_profile full;ensure_docker;refuse_second_stack;acquire_lock;ensure_layout;choose_storage;ensure_ca;make_leaf arm-backend;make_leaf arm-db;make_leaf arm-ui localhost testhost;reconcile_certs_env;write_env;verify_certs_env;write_host_overlay;ensure_nvidia_container_toolkit;install_udev_rule;link_armctl;stack_up;finish_up;ASSUME=ask RAW= MEDIA= ISO= STAGING= PREFIX= TAG=v3.1.0;ARGV=install --profile full;rc=0;" \
    "$(flow flow-full)"
ui_sans_out="$(
    hostname() {
        case "${1:-}" in
            -f) echo nas.lan ;;
            -I) echo "192.168.1.20 127.0.1.1 172.17.0.1 fe80::1 10.0.0.5" ;;
        esac
    }
    ui_leaf_sans | tr '\n' ' '
)"
check "install: the UI leaf carries the host's LAN IPv4 addresses, not loopback or IPv6" \
    "localhost nas.lan 192.168.1.20 172.17.0.1 10.0.0.5 " "${ui_sans_out}"
out="$(flow flow-offload --profile offload)"
has "install: offload runs the walkthrough after storage" "choose_storage;setup_remote_offload;ensure_ca;" "$out"
has "install: offload puts the callback address on the backend certificate" "make_leaf arm-backend 192.168.0.68;" "$out"
lacks "install: offload does not offer the local NVIDIA toolkit" "ensure_nvidia_container_toolkit" "$out"
has "install: offload ends with the verification table" "finish_up;offload_completion_report;" "$out"
has "install: a profile given by flag is not repeated in the restart arguments" "ARGV=install --profile offload;" "$out"
out="$(flow flow-ripper --profile ripper-only)"
lacks "install: ripper-only does not offer the NVIDIA toolkit" "ensure_nvidia_container_toolkit" "$out"
lacks "install: ripper-only has no offload walkthrough" "setup_remote_offload" "$out"
lacks "install: no second banner after the docker group restart" "banner" "$(ARMCTL_SG_REEXEC=1 flow flow-regroup)"
out="$(flow flow-nostart --no-start)"
lacks "install: --no-start does not start the stack" "stack_up" "$out"
has "install: --no-start still configures" "write_env;verify_certs_env;write_host_overlay;" "$out"
out="$(flow flow-flags --yes --raw-path /r --media-path=/m --iso-library-path /i --staging-path /s --image-prefix ghcr.io/fork)"
has "install: flags are parsed in both --x v and --x=v forms" "ASSUME=yes RAW=/r MEDIA=/m ISO=/i STAGING=/s PREFIX=ghcr.io/fork TAG=v3.1.0;" "$out"
out="$(flow flow-decline --no-host-changes)"
has "install: --no-host-changes declines host changes" "ASSUME=no " "$out"
set +e; out="$( (set -e; new_install flow-bad; ARMCTL_RELEASE_DIR="${REL}"; ARMCTL_ARGV=(install); cmd_install --bogus) 2>&1 )"; set -e
has "install: an unknown option is rejected" "unknown option for install: --bogus" "$out"
set +e; out="$( (set -e; new_install flow-noval; ARMCTL_RELEASE_DIR="${REL}"; ARMCTL_ARGV=(install); cmd_install --raw-path) 2>&1 )"; set -e
has "install: an option without its value is rejected" "--raw-path needs a value" "$out"
set +e; out="$( (set -e; new_install flow-nover; ARMCTL_RELEASE_DIR="${TMPROOT}/empty-rel"; mkdir -p "${ARMCTL_RELEASE_DIR}"; ARMCTL_ARGV=(install); cmd_install) 2>&1 )"; set -e
has "install: a bundle without VERSION is rejected" "no VERSION file" "$out"
# A re-run (an .env exists) is not checked for another stack.
out="$( flow_rerun() { ( ARM_DIR="${TMPROOT}/flow-rerun/arm"; mkdir -p "${ARM_DIR}/.armctl"; : > "${ARM_DIR}/.armctl/.env"; armctl_settings
        refuse_second_stack() { echo SECOND_STACK_CHECKED; }
        for fn in "${FLOW_STEPS[@]}"; do [[ "${fn}" == refuse_second_stack ]] || eval "${fn}() { :; }"; done
        ARMCTL_RELEASE_DIR="${REL}"; choose_profile() { PROFILE=full; }; write_env() { :; }; make_leaf() { :; }; banner() { :; }
        hostname() { echo testhost; }; ARMCTL_ARGV=(install)
        set +e; ( set -e; cmd_install ) </dev/null 2>&1; set -e ); }; flow_rerun )"
lacks "install: a re-run does not check for another stack" "SECOND_STACK_CHECKED" "$out"
flow flow-rotate --rotate-ca --yes >/dev/null
has "install: --rotate-ca says a running stack needs a restart for the new certificates" "keeps serving the old certificates until it is restarted" "$(cat "${TMPROOT}/flow.out")"

# Another armv3 stack on this host: a fresh install stops before writing anything.
second_stack() {  # second_stack <names docker ps -a prints> [docker rc]
    (
        STUB_NAMES="$1"; STUB_RC="${2:-0}"
        docker() { printf '%s\n' "${STUB_NAMES}"; return "${STUB_RC}"; }
        set +e
        ( set -e; refuse_second_stack; echo CONTINUED )
        echo "rc=$?"
        set -e
    ) 2>&1
}
out="$(second_stack $'armv3-db\narmv3-backend\nsomething-else')"
has "second stack: a fresh install stops" "rc=1" "$out"
lacks "second stack: nothing after the check runs" "CONTINUED" "$out"
has "second stack: the message names the fixed project name" "a stack with the project name armv3 exists on this host, running or stopped" "$out"
has "second stack: docker rm is offered when the other install is gone" "docker rm -f" "$out"
has "second stack: the containers are listed" "armv3-db armv3-backend" "$out"
out="$(second_stack $'other-app\nmy-armv3-thing')"
has "second stack: other containers are fine" "CONTINUED" "$out"
out="$(second_stack "" 1)"
has "second stack: an unanswered docker ps does not stop the install" "CONTINUED" "$out"
has "install: --help lists the options" "--offload-backend-url" "$(install_usage)"

# Unattended offload install, configure only, through the real flow: profile,
# storage, the offload walkthrough, certificates, .env, overlay and the
# completion table. Only the host and the remote are stubbed; the remote is
# unreachable, so every remote check fails. Nothing may wait on stdin and the
# run must reach the end with the failures in the completion table.
unattended_offload_install() {
    ARM_DIR="${TMPROOT}/unattended-$1/arm"; mkdir -p "${ARM_DIR}"; armctl_settings
    ARMCTL_RELEASE_DIR="${REL}"
    ensure_docker() { :; }; acquire_lock() { :; }; link_armctl() { :; }
    docker() { return 1; }
    hostname() { echo testhost; }
    ssh-keygen() { local f=""; while [[ $# -gt 0 ]]; do [[ "$1" == -f ]] && f="$2"; shift; done; : > "$f"; echo "ssh-ed25519 AAAA test" > "$f.pub"; }
    ssh-keyscan() { return 1; }
    ssh() { cat >/dev/null; return 255; }
    REMOTE_RUN=(false)
    BACKEND_RUNNING_TEST=(false)
    ARMCTL_ARGV=(install)
    local staging_flag=(--staging-path "${ARM_DIR}/shared-staging")
    [[ "${UNATTENDED_NO_STAGING:-}" == 1 ]] && staging_flag=()
    cmd_install --profile offload --offload-host ssh://sam@192.168.0.92 \
        --offload-backend-url https://192.168.0.68:8080 --no-host-changes --no-start \
        "${staging_flag[@]}"
    echo "INSTALL REACHED THE END"
}
set +e
out="$( ( set -e; UNATTENDED_NO_STAGING=1 unattended_offload_install nostaging ) </dev/null 2>&1 )"
rc=$?
set -e
check "unattended offload install without --staging-path: fails" "1" "$rc"
has "unattended offload install without --staging-path: says why" "needs a staging folder" "$out"
set +e
out="$( ( set -e; unattended_offload_install eof ) </dev/null 2>&1 )"
rc=$?
set -e
check "unattended offload install, stdin at end-of-input: exits 0" "0" "$rc"
has "unattended offload install: reaches the end" "INSTALL REACHED THE END" "$out"
has "unattended offload install: the completion table runs" "Remote offload verification (ssh://sam@192.168.0.92)" "$out"
has "unattended offload install: the table shows the failed ssh row" "ssh + docker access ......... FAIL" "$out"
has "unattended offload install: folder access is skipped without the image" "data path access ............ SKIPPED" "$out"
has "unattended offload install: the table shows the failed CA row" "CA fingerprint .............. FAIL" "$out"
has "unattended offload install: the table shows the failed image row" "transcode image ............. FAIL" "$out"
has "unattended offload install: the table shows the failed data paths row" "data paths .................. FAIL" "$out"
# Transcoders ship their logs over REST, so no logs folder is needed on the remote.
lacks "unattended offload install: no logs folder is required on the remote" "${TMPROOT}/unattended-eof/arm/logs" "$(grep -i missing <<<"$out")"
has "unattended offload install: the summary lists the skipped host changes" "skipped during this install" "$out"
has "unattended offload install: .env records the offload host" "ARM_TRANSCODE_DOCKER_HOST=ssh://sam@192.168.0.92" "$(cat "${TMPROOT}/unattended-eof/arm/.armctl/.env")"
# stdin an open pipe that never reaches end-of-input (a FIFO opened read-write).
mkfifo "${TMPROOT}/install.fifo"
exec 7<>"${TMPROOT}/install.fifo"
( set -e; unattended_offload_install pipe ) <&7 >"${TMPROOT}/install-pipe.out" 2>&1 &
pid=$!
waited=0
while kill -0 "${pid}" 2>/dev/null && (( waited < 300 )); do sleep 0.1; waited=$(( waited + 1 )); done
if kill -0 "${pid}" 2>/dev/null; then
    kill "${pid}" 2>/dev/null || true
    rc="blocked"
else
    set +e; wait "${pid}"; rc=$?; set -e
fi
exec 7>&-
check "unattended offload install, stdin an open pipe: does not block" "0" "${rc}"
has "unattended offload install, open pipe: the completion table shows the failures" "ssh + docker access ......... FAIL" "$(cat "${TMPROOT}/install-pipe.out")"

# layout and summary, for real
new_install layout; ( ensure_layout )
check "layout: certs folder is private" "700" "$(stat -c '%a' "${ARM_DIR}/certs")"
check "layout: state folder is private" "700" "$(stat -c '%a' "${ARM_STATE_DIR}")"
check "layout: backups folder is private (dumps hold secrets)" "700" "$(stat -c '%a' "${ARM_DIR}/backups")"
# backup_db, shared with setup-dev: the folder it writes to is made private too.
out="$( (
    new_install backup-mode; mkdir -p "${ARM_DIR}/backups"; chmod 755 "${ARM_DIR}/backups"
    NO_BACKUP=0; BACKUP_MIN_BYTES=1
    compose() { case "$1" in ps) echo arm-db ;; exec) printf -- '-- dump\n-- PostgreSQL database dump complete\n' ;; esac; }
    set +e; ( set -e; backup_db ) >/dev/null 2>&1; echo "rc=$?"; set -e
    echo "MODE=$(stat -c '%a' "${ARM_DIR}/backups")"
) )"
has "backup: the dump succeeds" "rc=0" "$out"
has "backup: the backups folder is made private" "MODE=700" "$out"
check "layout: logs folder is setgid, group-writable" "2775" "$(stat -c '%a' "${ARM_DIR}/logs")"
for d in db backups scripts iso-library; do
    check "layout: ${d} exists" "yes" "$( [[ -d "${ARM_DIR}/${d}" ]] && echo yes || echo no )"
done
out="$( (SKIPPED=("udev rule (no terminal to ask on)"); print_install_summary 1) )"
has "summary: names the URL" "https://localhost:8081" "$out"
has "summary: lists what was skipped" "udev rule (no terminal to ask on)" "$out"
has "summary: says how to revisit skipped steps" "armctl install" "$out"
out="$( (SKIPPED=(); print_install_summary 0) )"
has "summary: --no-start says how to start" "armctl up" "$out"
lacks "summary: nothing skipped, no skipped section" "skipped during this install" "$out"

# udev: consent gates the write; a current rule asks nothing
udev_case() {  # udev_case <rule current: yes|no> <ARMCTL_ASSUME>
    (
        command() { if [[ "$1" == -v && "$2" == udevadm ]]; then return 0; fi; builtin command "$@"; }
        # eval, so the helper's own $1 is baked into the stub.
        eval "udev_rule_current() { [[ $1 == yes ]]; }"
        ensure_udev_rule() { echo WROTE; }
        sudo() { return 0; }
        ARMCTL_ASSUME="$2"; SKIPPED=()
        install_udev_rule </dev/null
        echo "SKIPPED=${SKIPPED[*]:-}"
    )
}
lacks "udev: a current rule is not rewritten" "WROTE" "$(udev_case yes yes)"
has "udev: with consent the rule is written" "WROTE" "$(udev_case no yes)"
out="$(udev_case no ask)"
lacks "udev: no terminal does not write" "WROTE" "$out"
has "udev: the skip is recorded" "SKIPPED=udev rule" "$out"

# udev: consent given (--yes) but sudo cannot run without a password. The
# library's paste block is not used; the rule is left in the state folder with
# three plain commands, and the step is listed as skipped.
udev_nosudo() {
    (
        new_install udev-nosudo
        command() { if [[ "$1" == -v && "$2" == udevadm ]]; then return 0; fi; builtin command "$@"; }
        udev_rule_current() { return 1; }
        ensure_udev_rule() { echo WROTE; }
        sudo() { return 1; }
        ARMCTL_ASSUME=yes; SKIPPED=()
        install_udev_rule </dev/null
        echo "SKIPPED=${SKIPPED[*]:-}"
        if cmp -s "${ARM_STATE_DIR}/99-arm-no-automount.rules" <(printf '%s' "$(build_udev_rule_content)"); then
            echo "RULEFILE=same"
        fi
    ) 2>&1
}
out="$(udev_nosudo)"
lacks "udev, no sudo: the library's paste block is not used" "WROTE" "$out"
has "udev, no sudo: the step is listed as skipped" "SKIPPED=udev rule (sudo was not available" "$out"
has "udev, no sudo: the rule is left in the state folder, as the installed bytes" "RULEFILE=same" "$out"
has "udev, no sudo: command to install the file" "sudo install -m 0644 ${TMPROOT}/udev-nosudo/arm/.armctl/99-arm-no-automount.rules /etc/udev/rules.d/99-arm-no-automount.rules" "$out"
has "udev, no sudo: command to reload the rules" "sudo udevadm control --reload-rules" "$out"
has "udev, no sudo: command to trigger the block subsystem" "sudo udevadm trigger --subsystem-match=block" "$out"
lacks "udev, no sudo: no heredoc to paste" "<<'RULE'" "$out"

# --- prompt_valid at end of input ---------------------------------------------
# errexit off, as in the $(...) the walkthrough calls it from.
( set +e; prompt_valid "Host" valid_https_url "https://host:port" ) </dev/null >"${TMPROOT}/pv.out" 2>&1 &
pid=$!
waited=0
while kill -0 "${pid}" 2>/dev/null && (( waited < 50 )); do sleep 0.1; waited=$(( waited + 1 )); done
if kill -0 "${pid}" 2>/dev/null; then
    kill "${pid}" 2>/dev/null || true
    rc="loops"
else
    set +e; wait "${pid}"; rc=$?; set -e
fi
check "prompt_valid: end of input (Ctrl-D) stops instead of asking forever" "1" "${rc}"
has "prompt_valid: end of input is reported" "end of input" "$(cat "${TMPROOT}/pv.out")"

# --- remote GPU detection over ssh --------------------------------------------
# ssh's stderr is discarded by the function, so the stub records its arguments in a file.
out="$( (
    ssh() { cat >/dev/null; echo "ARGS $*" > "${TMPROOT}/ssh.args"; printf '[]\n\n'; }
    remote_detect_gpus ssh://sam@192.168.0.92:2222 /k/id >/dev/null
    cat "${TMPROOT}/ssh.args"
) )"
has "remote GPUs: the endpoint's port is passed with -p" "-p 2222 sam@192.168.0.92 bash -s" "$out"
lacks "remote GPUs: the port is not part of the destination" "192.168.0.92:2222" "$out"
out="$( ( ssh() { cat >/dev/null; echo "ARGS $*" > "${TMPROOT}/ssh.args"; printf '[]\n\n'; }; remote_detect_gpus ssh://sam@h /k/id >/dev/null; cat "${TMPROOT}/ssh.args" ) )"
has "remote GPUs: the destination without a port" "accept-new sam@h bash -s" "$out"
lacks "remote GPUs: no -p without a port" " -p " "$out"

# --- CA: a run stopped half way -----------------------------------------------
if command -v openssl >/dev/null 2>&1; then
    out="$( (
        ARM_CERTS_DIR="${TMPROOT}/half-ca"; mkdir -p "${ARM_CERTS_DIR}"
        echo partial > "${ARM_CERTS_DIR}/arm-ca.key"; chmod 400 "${ARM_CERTS_DIR}/arm-ca.key"
        set +e; ( set -e; ensure_ca ) >/dev/null 2>&1; echo "rc=$?"; set -e
        openssl x509 -noout -subject -in "${ARM_CERTS_DIR}/arm-ca.crt" 2>/dev/null || true
    ) )"
    has "CA: a half-written key from a stopped run is replaced" "rc=0" "$out"
    has "CA: a CA is generated after a stopped run" "ARM v3 Local CA" "$out"
else
    echo "skip - openssl not available"
fi

# --- UI certificate refresh ---------------------------------------------------
# ui_refresh <name> <SANs on the certificate, 'none' for no certificate, '' for
# one openssl cannot read> <hostname -I output>: run refresh_ui_leaf with
# openssl, hostname and make_leaf stubbed; print what it said and did.
ui_refresh() {
    (
        ARM_CERTS_DIR="${TMPROOT}/$1/certs"; mkdir -p "${ARM_CERTS_DIR}"
        stub_sans="$2" stub_ips="$3"; calls="${ARM_CERTS_DIR}/calls"; : > "${calls}"
        [[ "${stub_sans}" == none ]] || echo cert > "${ARM_CERTS_DIR}/arm-ui.crt"
        openssl() {
            echo "openssl $1" >> "${calls}"
            [[ -n "${stub_sans}" ]] || return 1
            printf 'X509v3 Subject Alternative Name: \n    %s\n' "${stub_sans}"
        }
        hostname() { case "${1:-}" in -f) echo nas.lan ;; -I) echo "${stub_ips}" ;; esac; }
        make_leaf() { echo "make_leaf $*"; }
        refresh_ui_leaf
        echo "REISSUED=${UI_LEAF_REISSUED}"
        cat "${calls}"
    ) 2>&1 | tr '\n' ';'
}
out="$(ui_refresh ui-new-addr "DNS:arm-ui, DNS:localhost, DNS:nas.lan, IP Address:192.168.1.20" "192.168.1.20 10.0.0.5")"
check "UI leaf: an address missing from the certificate re-issues it with every current address" \
    "  re-issuing the UI certificate: 10.0.0.5 is not on it;make_leaf arm-ui localhost nas.lan 192.168.1.20 10.0.0.5;REISSUED=1;openssl x509;" "$out"
out="$(ui_refresh ui-covered "DNS:arm-ui, DNS:localhost, DNS:nas.lan, IP Address:192.168.1.20, IP Address:10.0.0.5" "192.168.1.20")"
check "UI leaf: a certificate naming every current address is kept, also with an address the host lost" \
    "REISSUED=0;openssl x509;" "$out"
out="$(ui_refresh ui-renamed "DNS:arm-ui, DNS:localhost, DNS:old.lan, IP Address:192.168.1.20" "192.168.1.20")"
has "UI leaf: a new host name re-issues it" "re-issuing the UI certificate: nas.lan is not on it;make_leaf arm-ui localhost nas.lan 192.168.1.20;" "$out"
check "UI leaf: no certificate yet, nothing is issued and openssl is not asked" \
    "REISSUED=0;" "$(ui_refresh ui-none none "192.168.1.20")"
out="$(ui_refresh ui-unreadable "" "192.168.1.20")"
check "UI leaf: a certificate openssl cannot read is re-issued" \
    "  re-issuing the UI certificate: its addresses cannot be read;make_leaf arm-ui localhost nas.lan 192.168.1.20;REISSUED=1;openssl x509;" "$out"
out="$( (UI_SERVICE=arm-ui; compose() { echo "compose $*"; }; UI_LEAF_REISSUED=1; restart_ui_for_new_leaf) )"
check "UI leaf: a re-issued leaf restarts arm-ui once the stack is up" \
    "  restarting arm-ui to load the new UI certificate
compose restart arm-ui" "$out"
check "UI leaf: no re-issue, no restart" "" "$( (UI_SERVICE=arm-ui; compose() { echo "compose $*"; }; UI_LEAF_REISSUED=0; restart_ui_for_new_leaf) )"

# --- NVIDIA container toolkit -------------------------------------------------
# nv_case: an NVIDIA GPU on an apt host. NV_* variables shape docker and curl.
# Run standalone with errexit live, as in armctl, then report what was called.
nv_case() {
    (
        nvlog="${TMPROOT}/nv.log"; : > "${nvlog}"
        command() {
            if [[ "$1" == -v ]]; then
                case "$2" in
                    lspci|apt-get) return 0 ;;
                    nvidia-ctk) return "${NV_CTK:-1}" ;;
                esac
            fi
            builtin command "$@"
        }
        lspci() { echo "01:00.0 VGA compatible controller: NVIDIA Corporation GA102"; }
        docker() {
            case "$1" in
                info) printf '%s\n' "${NV_INFO:-}"; return "${NV_INFO_RC:-0}" ;;
                ps) if [[ "$*" == *label=* ]]; then printf '%s' "${NV_SPAWNED:-}"; else printf '%s\n' "${NV_NAMES:-}"; fi; return "${NV_PS_RC:-0}" ;;
            esac
        }
        curl() { echo "curl" >> "${nvlog}"; [[ "${NV_CURL:-ok}" == ok ]] && echo DATA; }
        sudo() { echo "sudo $*" >> "${nvlog}"; if [[ "$1" == gpg || "$1" == tee ]]; then cat >/dev/null; fi; return 0; }
        ARMCTL_ASSUME=yes; SKIPPED=(); ARMCTL_CMD=/x/arm/armctl
        set +e
        ( set -e; ensure_nvidia_container_toolkit; echo "CONTINUED SKIPPED=${SKIPPED[*]:-}" ) </dev/null
        echo "rc=$?"
        set -e
        echo "CALLS=$(tr '\n' ';' < "${nvlog}")"
    ) 2>&1
}
# docker can exit non-zero after printing the runtime list (SIGPIPE when a
# reader stops early); the output, not the exit code, says the toolkit is there.
out="$(NV_CTK=0 NV_INFO=" Runtimes: io.containerd.runc.v2 nvidia runc" NV_INFO_RC=141 nv_case)"
has "nvidia: an installed toolkit is recognised from docker info's output" "CALLS=" "$out"
lacks "nvidia: an installed toolkit installs nothing" "sudo " "$out"
lacks "nvidia: an installed toolkit downloads nothing" "curl" "$out"
out="$(NV_NAMES="armv3-backend" nv_case)"
lacks "nvidia: the ARM stack running, nothing is installed (it restarts Docker)" "sudo " "$out"
has "nvidia: the ARM stack running, the skip says to stop ARM first" "run '/x/arm/armctl down', then '/x/arm/armctl install' again" "$out"
has "nvidia: the ARM stack running, the install carries on" "CONTINUED" "$out"
out="$(NV_PS_RC=1 nv_case)"
lacks "nvidia: docker ps failing, nothing is installed" "sudo " "$out"
has "nvidia: docker ps failing, the skip says Docker could not be queried" "Docker could not be queried" "$out"
lacks "nvidia: docker ps failing, the user is not told to stop ARM" "armctl down" "$out"
out="$(NV_NAMES="someone-else" NV_SPAWNED="0123abcd" nv_case)"
lacks "nvidia: a spawned ripper or transcoder running, nothing is installed" "sudo " "$out"
out="$(NV_CURL=fail nv_case)"
has "nvidia: a failed install does not end the install" "CONTINUED" "$out"
has "nvidia: a failed install exits 0" "rc=0" "$out"
has "nvidia: a failed install is listed as skipped" "NVIDIA container toolkit (the install failed" "$out"
lacks "nvidia: a failed install does not restart Docker" "systemctl restart docker" "$out"
out="$(nv_case)"
has "nvidia: the install runs every step and restarts Docker last" "sudo nvidia-ctk runtime configure --runtime=docker;sudo systemctl restart docker;" "$out"
has "nvidia: the keyring is written without an overwrite question" "sudo gpg --batch --yes --dearmor" "$out"
has "nvidia: a good install skips nothing" "CONTINUED SKIPPED=" "$out"
lacks "nvidia: a good install skips nothing (no entry)" "CONTINUED SKIPPED=NVIDIA" "$out"

# --- upgrade: the old release fetches, then hands over ------------------------
# upgrade_case <name> <resolved tag> <fetch: ok|fail> [upgrade args...]
upgrade_case() {
    (
        ARM_DIR="${TMPROOT}/$1/arm"; mkdir -p "${ARM_DIR}/.armctl/releases/v3.1.0"; armctl_settings
        # UPG_LINK / UPG_ENV_TAG: where `current` and .env point (default v3.1.0).
        # UPG_HAVE: release folders already unpacked, with their VERSION.
        ln -sfn "releases/${UPG_LINK:-v3.1.0}" "${ARM_STATE_DIR}/current"
        printf 'ARMCTL_PROFILE=full\nARM_IMAGE_TAG=%s\n' "${UPG_ENV_TAG:-v3.1.0}" > "${ENV_FILE}"
        for r in ${UPG_HAVE:-}; do
            mkdir -p "${ARM_STATE_DIR}/releases/${r}"; echo "${r}" > "${ARM_STATE_DIR}/releases/${r}/VERSION"
            : > "${ARM_STATE_DIR}/releases/${r}/armctl.sh"
        done
        resolved="$2"; fetch="$3"; shift 3
        ARMCTL_RELEASE_DIR="${TMPROOT}/fake-rel"; mkdir -p "${ARMCTL_RELEASE_DIR}"
        log_file="${TMPROOT}/upgrade.log"; : > "${log_file}"
        # The release's own install.sh, as a stub.
        cat > "${ARMCTL_RELEASE_DIR}/install.sh" <<'STUB'
bootstrap_resolve_tag() { printf '%s' "${resolved}"; }
bootstrap_fetch_bundle() {
    echo "fetch $1 [${3:-}]" >> "${log_file}"
    if [[ "${fetch}" == fail ]]; then echo "ERROR: download failed" >&2; exit 1; fi
    mkdir -p "$2"
}
STUB
        run_new_release() { echo "handover $*" >> "${log_file}"; }
        rc=0; ( cmd_upgrade "$@" ) > "${TMPROOT}/upgrade.out" 2>&1 || rc=$?
        {
            echo "rc=${rc}"
            echo "TAG=$(grep '^ARM_IMAGE_TAG=' "${ENV_FILE}" | cut -d= -f2)"
            echo "CURRENT=$(readlink "${ARM_STATE_DIR}/current")"
        } >> "${log_file}"
        tr '\n' ';' < "${log_file}"
        cat "${TMPROOT}/upgrade.out"
    )
}
out="$(upgrade_case upg-same v3.1.0 ok)"
has "upgrade: already on the latest does nothing" "already on v3.1.0" "$out"
lacks "upgrade: already on the latest fetches nothing" "fetch " "$out"
out="$(upgrade_case upg-new v3.2.0 ok --force)"
has "upgrade: the new bundle is fetched" "fetch v3.2.0 []" "$out"
has "upgrade: the NEW release carries out the upgrade" "handover ${TMPROOT}/upg-new/arm/.armctl/releases/v3.2.0/armctl.sh apply-upgrade --from v3.1.0 --to v3.2.0 --force" "$out"
has "upgrade: the old release changes nothing itself" "TAG=v3.1.0;CURRENT=releases/v3.1.0;" "$out"
out="$(upgrade_case upg-named v3.2.0 ok --version v3.1.5)"
has "upgrade: --version names the target" "fetch v3.1.5 []" "$out"
out="$(upgrade_case upg-offline v3.2.0 fail)"
has "upgrade: a failed download stops" "rc=1" "$out"
lacks "upgrade: a failed download hands nothing over" "handover" "$out"
has "upgrade: a failed download leaves the install as it was" "TAG=v3.1.0;CURRENT=releases/v3.1.0;" "$out"
out="$(upgrade_case upg-bundle v3.2.0 ok --bundle /tmp/b.tar.gz)"
has "upgrade: --bundle without --version is refused" "--bundle needs --version" "$out"

# A run that stopped between the two halves of the switch. `current` is
# repointed first, so the usual stop leaves current on the new release and
# .env on the old one; a re-run finishes the upgrade from the unpacked bundle.
out="$(UPG_LINK=v3.2.0 UPG_HAVE=v3.2.0 upgrade_case upg-half v3.2.0 ok)"
has "upgrade: a half switch is noticed" "found an unfinished upgrade" "$out"
lacks "upgrade: a half switch reuses the unpacked bundle" "fetch " "$out"
has "upgrade: a half switch runs the new release's apply again" "handover ${TMPROOT}/upg-half/arm/.armctl/releases/v3.2.0/armctl.sh apply-upgrade --from v3.1.0 --to v3.2.0" "$out"
# The other way round (.env on the new release, current on the old one): not
# "already on", the upgrade runs again.
out="$(UPG_ENV_TAG=v3.2.0 upgrade_case upg-half-env v3.2.0 ok)"
lacks "upgrade: .env and current disagreeing is not 'already on'" "already on" "$out"
has "upgrade: .env ahead of current fetches the missing bundle" "fetch v3.2.0 []" "$out"
has "upgrade: .env ahead of current runs apply from the linked release" "apply-upgrade --from v3.1.0 --to v3.2.0" "$out"
lacks "upgrade: .env ahead of current is not called a revert" "reverting" "$out"

# A half switch where the resolved target is .env's own release: the run goes
# back, and says it is reverting, not finishing.
out="$(UPG_LINK=v3.2.0 UPG_HAVE=v3.2.0 upgrade_case upg-revert v3.1.0 ok)"
has "upgrade: a half switch back to .env's release says current goes back to it" "pointing current back at v3.1.0, the release ${TMPROOT}/upg-revert/arm/.armctl/.env names" "$out"
lacks "upgrade: a revert does not claim to finish the upgrade" "again to finish it" "$out"
has "upgrade: a revert runs apply from the linked release" "apply-upgrade --from v3.2.0 --to v3.1.0" "$out"
# An explicit --bundle is not silently ignored when the target is unpacked.
out="$(UPG_LINK=v3.2.0 UPG_HAVE=v3.2.0 upgrade_case upg-half-bundle v3.2.0 ok --version v3.2.0 --bundle /tmp/b.tar.gz)"
has "upgrade: a half switch with --bundle is refused" "rc=2" "$out"
has "upgrade: the --bundle refusal says why" "--bundle is not used" "$out"
lacks "upgrade: the --bundle refusal hands nothing over" "handover" "$out"

# Never an implicit move to an older release.
for pair in "v3.0.0 v3.1.0 yes" "v3.1.0 v3.0.0 no" "v3.0.0-rc3 v3.0.0 yes" "v3.0.0 v3.0.0-rc3 no" \
            "v3.1.0-rc1 v3.1.0-rc2 yes" "v3.1.0 v3.1.0 no" "v3.10.0 v3.9.0 no"; do
    read -r a b want <<<"${pair}"
    check "version_older ${a} ${b}" "${want}" "$(version_older "${a}" "${b}" && echo yes || echo no)"
done
out="$(UPG_ENV_TAG=v3.0.0-rc3 UPG_LINK=v3.0.0-rc3 upgrade_case upg-rc-stable v3.0.0 ok)"
has "upgrade: a pre-release moves up to its stable release" "apply-upgrade --from v3.0.0-rc3 --to v3.0.0" "$out"
out="$(upgrade_case upg-down v3.0.0 ok)"
has "upgrade: an implicit move to an older release is refused" "rc=1" "$out"
has "upgrade: the downgrade refusal names --version" "upgrade --version v3.0.0" "$out"
lacks "upgrade: a refused downgrade fetches nothing" "fetch " "$out"
out="$(upgrade_case upg-down-explicit v3.2.0 ok --version v3.0.0)"
has "upgrade: an explicit --version may go down" "apply-upgrade --from v3.1.0 --to v3.0.0" "$out"
out="$(upgrade_case upg-down-rc v3.1.0-rc2 ok)"
has "upgrade: an implicit move to a pre-release of the installed version is refused" "rc=1" "$out"
lacks "upgrade: that refusal hands nothing over" "handover" "$out"

# --- upgrade: the new release applies it --------------------------------------
# apply_case <name> <FAIL_AT step or ''> [<setup code> [apply-upgrade args...]]
apply_case() {
    (
        ARM_DIR="${TMPROOT}/$1/arm"; state="${ARM_DIR}/.armctl"
        mkdir -p "${state}/releases/v3.0.0" "${state}/releases/v3.1.0" "${state}/releases/v3.2.0"
        armctl_settings
        ln -sfn releases/v3.1.0 "${ARM_STATE_DIR}/current"
        printf 'ARMCTL_PROFILE=full\nARM_IMAGE_PREFIX=reg\nARM_IMAGE_TAG=v3.1.0\nARM_RIPPER_IMAGE=reg/arm-ripper:v3.1.0\n' > "${ENV_FILE}"
        chmod 600 "${ENV_FILE}"
        ARMCTL_RELEASE_DIR="${REL}"; IMAGE_PREFIX_ARG=""
        fail_at="$2"; extra="${3:-}"; extra_args=("${@:4}")
        log_file="${TMPROOT}/apply.log"; : > "${log_file}"
        for fn in "${STEPS[@]}"; do
            eval "${fn}() { echo ${fn} >> \"\${log_file}\"; if [[ \"\${fail_at}\" == ${fn} ]]; then exit 1; fi; }"
        done
        backend_started_at() { echo T1; }
        published_url() { :; }
        compose() { echo "compose $*" >> "${log_file}"; }
        HEALTH_RESULT="backend healthy"
        eval "${extra}"
        # Standalone, not after `||` or in an `if`: errexit is ignored in any
        # conditional context, which would hide the very failures under test.
        set +e
        ( set -e; cmd_apply_upgrade --from v3.1.0 --to v3.2.0 "${extra_args[@]+"${extra_args[@]}"}" ) > "${TMPROOT}/apply.out" 2>&1
        rc=$?
        set -e
        {
            echo "rc=${rc}"
            echo "TAG=$(grep '^ARM_IMAGE_TAG=' "${ARM_STATE_DIR}/.env" | cut -d= -f2)"
            echo "RIPPER=$(grep '^ARM_RIPPER_IMAGE=' "${ARM_STATE_DIR}/.env" | cut -d= -f2)"
            echo "CURRENT=$(readlink "${ARM_STATE_DIR}/current")"
            echo "RELEASES=$(cd "${ARM_STATE_DIR}/releases" && echo *)"
            echo "MODE=$(stat -c '%a' "${ARM_STATE_DIR}/.env")"
            echo "TMPLINK=$( [[ -e "${ARM_STATE_DIR}/current.new" || -L "${ARM_STATE_DIR}/current.new" ]] && echo left || echo none)"
        } >> "${log_file}"
        tr '\n' ';' < "${log_file}"
        cat "${TMPROOT}/apply.out"
    )
}
out="$(apply_case apply-ok '')"
has "apply: pull, verify, guard and backup all come before the switch" \
    "select_up_services;pull_images;verify_images_present;guard_running_spawned;refresh_arm_gpus;refresh_ui_leaf;backup_db;apply_selinux_labels;remove_spawned_containers;remove_retired_services;compose up -d --no-build;restart_ui_for_new_leaf;respawn_rippers_if_needed;wait_for_backend;rc=0;" "$out"
has "apply: .env is on the new release" "TAG=v3.2.0;RIPPER=reg/arm-ripper:v3.2.0;" "$out"
has "apply: current points at the new release" "CURRENT=releases/v3.2.0;" "$out"
has "apply: the previous release is kept, older ones pruned" "RELEASES=v3.1.0 v3.2.0;" "$out"
has "apply: .env stays private" "MODE=600;" "$out"
has "apply: the switch is announced" "switched to v3.2.0" "$out"

for step in pull_images verify_images_present guard_running_spawned backup_db; do
    out="$(apply_case "apply-${step}" "${step}")"
    has "apply: a failure at ${step} stops the upgrade" "rc=1;" "$out"
    has "apply: a failure at ${step} leaves .env on the old release" "TAG=v3.1.0;RIPPER=reg/arm-ripper:v3.1.0;" "$out"
    has "apply: a failure at ${step} leaves current on the old release" "CURRENT=releases/v3.1.0;" "$out"
    lacks "apply: a failure at ${step} removes no container" "remove_spawned_containers" "$out"
done

out="$(apply_case apply-unhealthy wait_for_backend)"
has "apply: an unhealthy backend after the switch is an error" "rc=1;" "$out"
has "apply: the install stays on the new release" "TAG=v3.2.0;" "$out"
has "apply: the user is told it was not rolled back, and why" "not rolled back" "$out"
has "apply: the previous release is still there for a manual rollback" "RELEASES=v3.0.0 v3.1.0 v3.2.0;" "$out"
has "apply: the user is told where the previous release is" "releases/v3.1.0" "$out"
has "apply: the user is told armctl up tries the start again" "try the start again with: ${ARMCTL_CMD} up" "$out"

# The switch repoints `current` before it replaces .env, and does it in one step.
out="$(apply_case apply-ok2 '')"
has "apply: the switch leaves no temporary link behind" "TMPLINK=none;" "$out"
# shellcheck disable=SC2016  # evaluated inside apply_case, on purpose
out="$(apply_case apply-lnfail '' 'ln() { return 1; }')"
has "apply: a failed link stops the upgrade" "rc=1;" "$out"
has "apply: a failed link leaves .env on the old release" "TAG=v3.1.0;RIPPER=reg/arm-ripper:v3.1.0;" "$out"
has "apply: a failed link leaves current on the old release" "CURRENT=releases/v3.1.0;" "$out"
has "apply: a failed link says the install is still on the old release" "the install is still on v3.1.0" "$out"
lacks "apply: a failed link starts nothing" "remove_spawned_containers" "$out"
# shellcheck disable=SC2016  # evaluated inside apply_case, on purpose
out="$(apply_case apply-envfail '' 'mv() { if [[ "$1" == *.env.next ]]; then return 1; fi; command mv "$@"; }')"
has "apply: a failed .env replace stops the upgrade" "rc=1;" "$out"
has "apply: a failed .env replace puts current back" "TAG=v3.1.0;RIPPER=reg/arm-ripper:v3.1.0;CURRENT=releases/v3.1.0;" "$out"
has "apply: a failed .env replace says the install is still on the old release" "could not replace ${TMPROOT}/apply-envfail/arm/.armctl/.env; the install is still on v3.1.0" "$out"
has "apply: a failed .env replace leaves no temporary link" "TMPLINK=none;" "$out"
lacks "apply: a failed .env replace starts nothing" "remove_spawned_containers" "$out"

# The same failure in a run that finishes an interrupted switch: `current`
# already named the new release, so nothing is put back and the message says so.
# shellcheck disable=SC2016  # evaluated inside apply_case, on purpose
out="$(apply_case apply-heal-envfail '' 'ln -sfn releases/v3.2.0 "${ARM_STATE_DIR}/current"; mv() { if [[ "$1" == *.env.next ]]; then return 1; fi; command mv "$@"; }')"
has "apply, heal: a failed .env replace stops the upgrade" "rc=1;" "$out"
has "apply, heal: current stays on the new release" "TAG=v3.1.0;RIPPER=reg/arm-ripper:v3.1.0;CURRENT=releases/v3.2.0;" "$out"
has "apply, heal: the message describes the real state" "still names v3.1.0, while ${TMPROOT}/apply-heal-envfail/arm/.armctl/current points at v3.2.0" "$out"
lacks "apply, heal: it does not claim the install is on the old release" "the install is still on v3.1.0" "$out"

# The same failure in a run that was pointing `current` back at .env's release
# (.env names another release than --from): it stays half-switched, and says so.
# shellcheck disable=SC2016  # evaluated inside apply_case, on purpose
out="$(apply_case apply-revert-envfail '' 'sed -i "s/^ARM_IMAGE_TAG=.*/ARM_IMAGE_TAG=v3.0.5/" "${ENV_FILE}"; mv() { if [[ "$1" == *.env.next ]]; then return 1; fi; command mv "$@"; }')"
has "apply, revert: a failed .env replace stops the upgrade" "rc=1;" "$out"
has "apply, revert: the message says the install is still half-switched" "the install is still half-switched: ${TMPROOT}/apply-revert-envfail/arm/.armctl/.env names v3.0.5, ${TMPROOT}/apply-revert-envfail/arm/.armctl/current names v3.1.0" "$out"
lacks "apply, revert: it does not claim the install is on --from" "the install is still on v3.1.0" "$out"

# A failed start after the switch is reported like an unhealthy backend.
# The real go_live, with only `compose up` failing: it must stop right there.
# shellcheck disable=SC2016  # evaluated inside apply_case, on purpose
out="$(apply_case apply-start-fails '' 'compose() { echo "compose $*" >> "${log_file}"; [[ "$1" != up ]]; }')"
has "apply: a failed compose up stops go_live before the respawn" "compose up -d --no-build;rc=1;" "$out"
lacks "apply: a failed compose up does not respawn rippers" "respawn_rippers_if_needed" "$out"
has "apply: a failed start after the switch is an error" "rc=1;" "$out"
has "apply: a failed start is reported as not rolled back" "not rolled back" "$out"
has "apply: a failed start names the previous release" "releases/v3.1.0" "$out"
has "apply: a failed start stays on the new release" "TAG=v3.2.0;RIPPER=reg/arm-ripper:v3.2.0;CURRENT=releases/v3.2.0;" "$out"
has "apply: a failed start prunes nothing" "RELEASES=v3.0.0 v3.1.0 v3.2.0;" "$out"
lacks "apply: a failed start does not wait for the backend" "wait_for_backend" "$out"

# The backup named in the report is the one taken in this run, never a stale one.
# shellcheck disable=SC2016  # evaluated inside apply_case, on purpose
stale='mkdir -p "${ARM_DIR}/backups"; : > "${ARM_DIR}/backups/pg-backup-20200101T000000Z.sql.gz"'
out="$(apply_case apply-nobackup wait_for_backend "${stale}" --no-backup)"
has "apply: --no-backup, the report says no backup was taken" "No database backup was taken (--no-backup)" "$out"
lacks "apply: --no-backup, a stale backup is not named" "pg-backup-20200101T000000Z" "$out"
out="$(apply_case apply-ownbackup wait_for_backend "${stale}; backup_db() { echo backup_db >> \"\${log_file}\"; BACKUP_FILE=\"\${ARM_DIR}/backups/pg-backup-20260101T000000Z.sql.gz\"; }")"
has "apply: the report names the backup taken in this run" "Database backup from before the switch: ${TMPROOT}/apply-ownbackup/arm/backups/pg-backup-20260101T000000Z.sql.gz" "$out"
lacks "apply: the report does not name the stale backup" "pg-backup-20200101T000000Z" "$out"

# --version becomes a folder name, so it must not name another folder.
out="$(upgrade_case upg-badver v3.2.0 ok --version ../.. --bundle /tmp/b.tar.gz)"
has "upgrade: a path-like --version is refused" "is not a valid release tag" "$out"
has "upgrade: a path-like --version exits 2" "rc=2" "$out"
lacks "upgrade: a path-like --version fetches nothing" "fetch " "$out"

# --- offload folder access as the transcoder's uid:gid ---------------------------
# The remote gets one shell-quoted command string over ssh; the fake records it
# and answers as the probe container would.
access_case() {  # access_case <answer> <rc> -> verify_offload_access's result
    ( fake_remote() { printf '%s' "$1" > "${TMPROOT}/access.cmd"; printf '%s\n' "$ACCESS_ANSWER"; return "$ACCESS_RC"; }
      REMOTE_RUN=(fake_remote); ACCESS_ANSWER="$1"; ACCESS_RC="$2"
      verify_offload_access "arm-transcode:v3.9.9" "1001:1000" \
          "/nfs/My Passport/staging" "/nfs/media" )
}
check "offload access: a probe that can read and write passes" "PASS" "$(access_case PASS 0)"
cmd="$(cat "${TMPROOT}/access.cmd")"
has "offload access: runs as the transcoder's uid:gid" "--user 1001:1000" "$cmd"
has "offload access: no network for the probe" "--network none" "$cmd"
has "offload access: staging is mounted read-only, quoted for the remote shell" '/nfs/My\ Passport/staging:/staging:ro' "$cmd"
has "offload access: media is mounted read-write" "/nfs/media:/media " "$cmd"
lacks "offload access: logs is not mounted (transcoders ship logs over REST)" ":/logs" "$cmd"
has "offload access: uses the transcode image" "arm-transcode:v3.9.9" "$cmd"
check "offload access: names what the uid:gid cannot do" "FAIL read:staging write:media" "$(access_case 'FAIL read:staging write:media' 0)"
check "offload access: a probe that cannot run is FAIL_RUN" "FAIL_RUN" "$(access_case 'Unable to find image' 125)"
# The remote parses the command string back into the same words.
eval "set -- $cmd"
check "offload access: the quoted command keeps the staging mount as one word" "/nfs/My Passport/staging:/staging:ro" "$(for a in "$@"; do [[ "$a" == *:/staging:ro ]] && printf '%s' "$a"; done)"
probe_word="${*: -1}"
# The remote's login shell may be dash: no bash-only $'...' quoting.
lacks "offload access: the command has no bash-only \$'...' quoting" "\$'" "$cmd"
if command -v dash >/dev/null 2>&1; then
    # shellcheck disable=SC2016  # $a is expanded by dash, not here
    dash_words="$(dash -c "for a in $cmd; do printf '%s\n' \"\$a\"; done")"
    has "offload access: dash reads the staging mount as one word" "/nfs/My Passport/staging:/staging:ro" "$dash_words"
    check "offload access: dash reads the probe script unchanged" "$probe_word" "$(tail -n1 <<<"$dash_words")"
fi

# --- dispatch -----------------------------------------------------------------
rc=0; (ARM_DIR="${TMPROOT}/settings/arm"; current_uid() { echo 1000; }; armctl_main frobnicate) >/dev/null 2>&1 || rc=$?
check "an unknown command exits 2" "2" "$rc"
has "help lists the commands" "upgrade" "$(armctl_main help)"
has "help lists --no-pull" "--no-pull" "$(armctl_main help)"

# --- SELinux overlay (lib/selinux.sh) -----------------------------------------
# A `docker compose config` document in compose's own long form, as the
# overlay writer reads it, written the way Compose 2.40 prints (a `bind:`
# block without create_host_path has it off). Paths are filled in per case.
se_config() {  # se_config <arm dir> <outside dir> <device dir>
    cat <<EOF
name: armv3
services:
  arm-backend:
    command:
      - sh
      - -c
      - |
        source: not-a-mount
    volumes:
      - type: bind
        source: $1/logs
        target: /logs
        bind:
          create_host_path: true
      - type: bind
        source: "$1/my certs/ca.crt"
        target: /etc/ssl/arm/arm-ca.crt
        read_only: true
        bind:
          create_host_path: true
      - type: bind
        source: $1/raw
        target: /raw
        bind:
          create_host_path: true
          propagation: rslave
      - type: bind
        source: $2
        target: /ingress
        read_only: true
        bind:
          create_host_path: true
      - type: bind
        source: $1-other
        target: /sibling
        bind:
          create_host_path: true
      - type: bind
        source: /var/run/docker.sock
        target: /var/run/docker.sock
        bind:
          create_host_path: true
      - type: bind
        source: $3
        target: /host-disk
        read_only: true
        bind:
          create_host_path: true
      - type: volume
        source: arm-data
        target: /data
        volume: {}
  arm-db:
    volumes:
      - type: bind
        source: $1/db
        target: /var/lib/postgresql
        bind: {}
      - type: bind
        source: $2
        target: /ingress-again
        bind: {}
      - type: bind
        source: "$1/we\"ird\\\\dir"
        target: /weird
        bind:
          create_host_path: true
      - type: bind
        source: '$1/it''s'
        target: /quoted
        bind:
          create_host_path: true
      - type: bind
        source: $1/plain
        target: /plain
      - type: bind
        source: $1/rec
        target: /rec
        bind:
          create_host_path: true
          recursive: readonly
  arm-ui:
    image: reg/arm-ui:v3.1.0
volumes:
  arm-data:
    name: armv3_arm-data
EOF
}
# se_overlay <case> <stub code>: the overlay for se_config, then a ---- line,
# then what the run printed to stderr. Sockets, labels and filesystems are
# stubs: the device folder is devtmpfs labelled device_t, everything else a
# Linux filesystem labelled user_home_t.
se_overlay() {
    (
        new_install "$1"
        dev="${TMPROOT}/$1/fakedev/disk"
        mkdir -p "${ARM_DIR}/logs" "${ARM_DIR}/raw" "${ARM_DIR}/db" "${ARM_DIR}/my certs" \
            "${ARM_DIR}/we\"ird\\dir" "${ARM_DIR}/it's" "${ARM_DIR}/plain" "${ARM_DIR}/rec" \
            "${ARM_DIR}-other" "${TMPROOT}/$1/outside" "${dev}"
        touch "${ARM_DIR}/my certs/ca.crt"
        selinux_is_socket() { [[ "$1" == /var/run/docker.sock ]]; }
        selinux_label_type() { case "$1" in */fakedev/*) echo device_t ;; *) echo user_home_t ;; esac; }
        se_fs() { echo ext2/ext3; }
        selinux_fs_type() { case "$1" in */fakedev/*) echo devtmpfs ;; *) se_fs ;; esac; }
        selinux_bool_on() { return 1; }
        eval "$2"
        se_config "${ARM_DIR}" "${TMPROOT}/$1/outside" "${dev}" \
            | selinux_overlay_from_config armctl 2> "${TMPROOT}/$1.err"
        echo ----
        cat "${TMPROOT}/$1.err"
    )
}
out="$(se_overlay se-base '')"
ov="${out%%----*}"
notes="${out#*----}"
A="${TMPROOT}/se-base/arm"
has "selinux: the backend runs unlabelled for the docker socket" $'  arm-backend:\n    security_opt:\n      - label=disable\n    volumes:' "$ov"
has "selinux: a folder under the arm dir is labelled, create_host_path kept" \
    $'        target: "/logs"\n        bind:\n          create_host_path: true\n          selinux: z' "$ov"
has "selinux: a read-only file keeps read_only, a spaced path is quoted" \
    "        source: \"${A}/my certs/ca.crt\""$'\n        target: "/etc/ssl/arm/arm-ca.crt"\n        read_only: true' "$ov"
# Compose hands Docker `selinux: z` only on a mount it passes as a -v string.
# One with create_host_path off, or propagation or recursive set, goes through
# Docker's Mount API, which drops the label: left out, with a hint instead.
lacks "selinux: a mount with create_host_path off is not labelled" '"/var/lib/postgresql"' "$ov"
has "selinux: it gets the chcon hint, with the reason" \
    "${A}/db is labelled user_home_t, which containers cannot use, and Compose cannot relabel it: its create_host_path is off, so Docker mounts it through its Mount API, which ignores selinux: z." "$notes"
has "selinux: the hint for a folder inside gives the command" \
    "Give it the container label once: sudo chcon -R -t container_file_t '${A}/db'" "$notes"
lacks "selinux: a folder inside is not called outside" "${A}/db is labelled user_home_t, which containers cannot use. It is outside" "$notes"
lacks "selinux: a mount that sets propagation is not labelled" '"/raw"' "$ov"
has "selinux: the propagation is named in its hint" "${A}/raw is labelled user_home_t, which containers cannot use, and Compose cannot relabel it: it sets propagation: rslave," "$notes"
lacks "selinux: a mount that sets recursive is not labelled" '"/rec"' "$ov"
has "selinux: the recursive setting is named in its hint" "Compose cannot relabel it: it sets recursive: readonly," "$notes"
has "selinux: a mount with no bind: block is labelled, create_host_path spelled out" \
    $'        target: "/plain"\n        bind:\n          create_host_path: true\n          selinux: z' "$ov"
has "selinux: a double-quoted source is unescaped, then quoted again" \
    "        source: \"${A}/we\\\"ird\\\\dir\""$'\n        target: "/weird"' "$ov"
has "selinux: a single-quoted source is unescaped" "        source: \"${A}/it's\"" "$ov"
lacks "selinux: a mount without propagation does not gain it" $'target: "/logs"\n        bind:\n          create_host_path: true\n          propagation' "$ov"
lacks "selinux: the socket itself is not relabelled" "/var/run/docker.sock" "$ov"
lacks "selinux: a device folder is not relabelled" "/host-disk" "$ov"
lacks "selinux: a folder outside the arm dir is not relabelled" "/ingress" "$ov"
lacks "selinux: a sibling of the arm dir (arm-other) is outside it" "/sibling" "$ov"
lacks "selinux: a service with no bind mounts is left out" "arm-ui" "$ov"
lacks "selinux: a block scalar is not read as a mount" "not-a-mount" "$ov"
lacks "selinux: a device folder (devtmpfs) gets no chcon hint" "fakedev" "$notes"
lacks "selinux: device_t is never reported" "device_t" "$notes"
has "selinux: the outside folder's wrong label is reported" "${TMPROOT}/se-base/outside is labelled user_home_t" "$notes"
check "selinux: a folder mounted twice is reported once" "1" "$(grep -c "se-base/outside is labelled" <<<"$notes")"
has "selinux: the sibling arm-other is reported as outside" "${A}-other is labelled user_home_t" "$notes"
has "selinux: the report names the fix" "sudo chcon -R -t container_file_t '${TMPROOT}/se-base/outside'" "$notes"
has "selinux: the run says what it labelled" "labelling 5 bind-mounted path(s)" "$notes"
# Compose 5 reads the same `bind: {}` as create_host_path on: the database
# folder is then labelled, with the value spelled out for any version.
out="$(SELINUX_CHP_UNSTATED=1 se_overlay se-compose5 '')"
has "selinux: on Compose 5, a bind: {} mount is labelled, create_host_path written as true" \
    $'        target: "/var/lib/postgresql"\n        bind:\n          create_host_path: true\n          selinux: z' "${out%%----*}"
has "selinux: on Compose 5, one more folder is labelled" "labelling 6 bind-mounted path(s)" "${out#*----}"
lacks "selinux: every labelled mount states create_host_path" $'        bind:\n          selinux: z' "${out%%----*}"
has "selinux: the run names the unlabelled service" "arm-backend mounts the Docker socket" "$notes"

out="$(se_overlay se-ok 'selinux_label_type() { echo container_file_t; }')"
lacks "selinux: an outside folder already labelled for containers is not reported" "is labelled" "${out#*----}"

out="$(se_overlay se-nfs 'se_fs() { echo nfs; }')"
lacks "selinux: nothing on NFS is relabelled (Docker would fail to)" "selinux: z" "${out%%----*}"
has "selinux: NFS gets the boolean hint" "sudo setsebool -P virt_use_nfs 1" "${out#*----}"
# Ten paths can take a hint (eight inside, the sibling, the outside folder,
# which is mounted twice); the device folder takes none.
check "selinux: the NFS hint is given once per path" "10" "$(grep -c 'setsebool' <<<"${out#*----}")"
# shellcheck disable=SC2016 # the stub body is evaluated later, single quotes are intended
out="$(se_overlay se-nfs-on 'se_fs() { echo nfs; }; selinux_bool_on() { [[ "$1" == virt_use_nfs ]]; }')"
lacks "selinux: no NFS hint once virt_use_nfs is on" "setsebool" "${out#*----}"
out="$(se_overlay se-cifs 'se_fs() { echo cifs; }')"
has "selinux: CIFS gets the samba boolean" "sudo setsebool -P virt_use_samba 1" "${out#*----}"
out="$(se_overlay se-fuse 'se_fs() { echo fuse.sshfs; }')"
has "selinux: FUSE gets the fusefs boolean" "sudo setsebool -P virt_use_fusefs 1" "${out#*----}"
out="$(se_overlay se-vfat 'se_fs() { echo vfat; }')"
has "selinux: a filesystem with no boolean gets the context= advice" 'Mount it with context="system_u:object_r:container_file_t:s0"' "${out#*----}"
lacks "selinux: a filesystem with no boolean gets no setsebool" "setsebool" "${out#*----}"

out="$(new_install se-none; printf 'services:\n  arm-db:\n    image: postgres:18\n' | selinux_overlay_from_config armctl 2>/dev/null)"
has "selinux: nothing to label gives an empty overlay" $'\nservices: {}' "$out"
out="$(new_install se-missing; printf 'services:\n  arm-db:\n    volumes:\n      - type: bind\n        source: %s/gone\n        target: /gone\n' "${ARM_DIR}" | selinux_plan)"
check "selinux: a source that does not exist needs no plan line" "" "$out"

# --- reading compose's YAML (selinux_bind_mounts) ------------------------------
# se_mounts <lines>: what the reader prints for one service whose volumes: list
# is <lines>, indented as compose writes them; tabs are shown as |.
se_mounts() {
    printf 'services:\n  svc:\n    volumes:\n%s\n' "$1" | selinux_bind_mounts | tr '\t' '|'
}
# se_src <lines>: the same for one bind mount at /t whose source is <lines>
# (the first line is what follows "source:").
se_src() {
    se_mounts "      - type: bind
        source: $1
        target: /t"
}
# Compose folds a long value at a space onto lines indented two deeper.
check "yaml: a folded plain value is joined with one space" "svc|/t|0|1|-|/srv/arm/raw/A long folder name/rips" \
    "$(se_src $'/srv/arm/raw/A long folder\n          name/rips')"
check "yaml: a value folded over three lines" "svc|/t|0|1|-|/a b c d" "$(se_src $'/a b\n          c\n          d')"
check "yaml: a value that starts on the line after its key" "svc|/t|0|1|-|/srv/a b" "$(se_src $'\n          /srv/a b')"
check "yaml: a folded target is joined too" "svc|/a long target name|0|1|-|/s" \
    "$(se_mounts $'      - type: bind\n        source: /s\n        target: /a long\n          target name')"
check "yaml: the keys under bind: are still read after a folded value" "svc|/t|1|1|propagation=rslave|/a long name" \
    "$(se_mounts $'      - type: bind\n        source: /a long\n          name\n        target: /t\n        read_only: true\n        bind:\n          create_host_path: true\n          propagation: rslave')"
check "yaml: a folded single-quoted value; two quotes are one" "svc|/t|0|1|-|/it's a b: c" \
    "$(se_src $'\'/it\'\'s a\n          b: c\'')"
check "yaml: blanks after a closing quote are not text" "svc|/t|0|1|-|/a" "$(se_src "'/a'  ")"
# Double quotes: every escape is decoded in one pass from the left.
check "yaml: an escaped backslash, an escaped quote and a trailing escaped backslash" "svc|/t|0|1|-|/a\\\"b\\" \
    "$(se_src '"/a\\\"b\\"')"
check "yaml: hex and unicode escapes decode to UTF-8" $'svc|/t|0|1|-|/xA\xc3\xa9\xf0\x9f\x8e\xac/\xc2\xa0y' \
    "$(se_src '"/x\x41é\U0001F3AC\/\_y"')"
check "yaml: an escaped space that starts a folded line is kept" "svc|/t|0|1|-|/a b  c" "$(se_src $'"/a b\n          \\ c"')"
check "yaml: a backslash that ends a line joins it to the next with nothing" "svc|/t|0|1|-|/ab" \
    "$(se_src $'"/a\\\n          b"')"
check "yaml: an escaped space just before a break is kept" "svc|/t|0|1|-|/a  b" "$(se_src $'"/a\\ \n          b"')"
check "yaml: UTF-8 and a no-break space in a plain value pass through" $'svc|/t|0|1|-|/\xc3\xa9\xc2\xa0x' \
    "$(se_src $'/\xc3\xa9\xc2\xa0x')"
# create_host_path as Compose acts on it (lib/selinux.sh). With no bind:
# block every version creates the folder; the key, when there, is the value;
# a bind: block without it is off on Compose 2.40 (0) and on on Compose 5 (1).
se_chp() {  # se_chp <0|1: SELINUX_CHP_UNSTATED> <bind lines, or '' for none>
    local bind=""
    if [[ -n "$2" ]]; then bind=$'\n'"$2"; fi
    SELINUX_CHP_UNSTATED="$1" se_mounts "      - type: bind
        source: /s
        target: /t${bind}" | cut -d'|' -f4,5
}
for u in 0 1; do
    check "yaml: no bind: block creates the folder (unstated=$u)" "1|-" "$(se_chp "$u" '')"
    check "yaml: create_host_path: true (unstated=$u)" "1|-" "$(se_chp "$u" $'        bind:\n          create_host_path: true')"
    check "yaml: create_host_path: false (unstated=$u)" "0|-" "$(se_chp "$u" $'        bind:\n          create_host_path: false')"
    check "yaml: bind: {} reads as this Compose means it (unstated=$u)" "$u|-" "$(se_chp "$u" '        bind: {}')"
    check "yaml: a bind: block with only a label reads the same (unstated=$u)" "$u|-" \
        "$(se_chp "$u" $'        bind:\n          selinux: z')"
    check "yaml: propagation and recursive are carried, in that order (unstated=$u)" "$u|propagation=rslave,recursive=readonly" \
        "$(se_chp "$u" $'        bind:\n          recursive: readonly\n          propagation: rslave')"
done
check "yaml: each mount starts afresh (no bind: after one with false)" $'0|-\n1|-' \
    "$(SELINUX_CHP_UNSTATED=0 se_mounts $'      - type: bind\n        source: /a\n        target: /a\n        bind:\n          create_host_path: false\n      - type: bind\n        source: /b\n        target: /b' | cut -d'|' -f4,5)"

# Why Compose would drop the label, per mount.
check "selinux: a -v mount has no reason" "" "$(selinux_mount_api_why 1 -)"
check "selinux: create_host_path off is a reason" "its create_host_path is off" "$(selinux_mount_api_why 0 -)"
check "selinux: options are named" "it sets propagation: rslave and recursive: readonly" \
    "$(selinux_mount_api_why 1 propagation=rslave,recursive=readonly)"
check "selinux: both are named (Compose 2.40, propagation alone)" "its create_host_path is off and it sets propagation: rslave" \
    "$(selinux_mount_api_why 0 propagation=rslave)"

# selinux_compose_style asks Compose once, by how it prints a short-form mount.
se_style() {  # se_style <probe output>: SELINUX_CHP_UNSTATED, then how often it asked
    (
        SELINUX_CHP_UNSTATED=""
        probe_out="$1" asked="${TMPROOT}/se-style-asked"
        : > "${asked}"
        selinux_compose_probe() { echo x >> "${asked}"; printf '%s\n' "${probe_out}"; }
        selinux_compose_style
        selinux_compose_style
        echo "${SELINUX_CHP_UNSTATED} asked=$(wc -l < "${asked}")"
    )
}
check "selinux style: Compose 2.40's output (create_host_path: true) means unstated is off" "0 asked=1" \
    "$(se_style $'      - type: bind\n        bind:\n          create_host_path: true')"
check "selinux style: Compose 5's output (bind: {}) means unstated is on" "1 asked=1" \
    "$(se_style $'      - type: bind\n        bind: {}')"
check "selinux style: no answer at all assumes Compose 5" "1 asked=1" "$(se_style '')"
check "selinux style: an answer already given is kept" "0" \
    "$(SELINUX_CHP_UNSTATED=0; selinux_compose_probe() { echo 1 >&2; }; selinux_compose_style 2>&1; echo "${SELINUX_CHP_UNSTATED}")"

# A source or target that cannot be read, or that the plan and the overlay
# cannot carry, is reported instead of guessed at.
UNSAFE="a control character or line break in the path"
se_bad() {  # se_bad <label> <why> <source lines>
    check "yaml: $1" "!|svc|the source for /t|$2" "$(se_src "$3")"
}
se_bad "no closing double quote" "no closing quote" '"/a'
se_bad "a lone backslash before the end" "no closing quote" "\"/a\\"
se_bad "no closing single quote" "no closing quote" "'/a"
se_bad "two single quotes at the end are one quote, not the close" "no closing quote" "'/a''"
se_bad "text after a closing double quote" "text after the closing quote" '"/a" x'
se_bad "text after a closing single quote" "text after the closing quote" "'/a' x"
se_bad "an unknown escape" 'an escape it cannot use (\q)' '"/a\q"'
se_bad "a \\x escape with bad digits" 'an escape it cannot use (\x)' '"/a\xZZ"'
se_bad "a \\x escape cut short" 'an escape it cannot use (\x)' '"/a\x4"'
se_bad "a \\x00 escape (NUL)" 'an escape it cannot use (\x)' '"/a\x00"'
se_bad "a \\0 escape (NUL)" 'an escape it cannot use (\0)' '"/a\0"'
se_bad "a surrogate code point" 'an escape it cannot use (\u)' '"/a\uD800"'
se_bad "a code point past U+10FFFF" 'an escape it cannot use (\U)' '"/a\U00110000"'
se_bad "a block scalar" "a YAML form it cannot read" $'|-\n          /a/b'
se_bad "an alias" "a YAML form it cannot read" '*x'
se_bad "a blank line inside the value" "${UNSAFE}" $'/a\n\n          b'
se_bad "an escaped tab" "${UNSAFE}" '"/a\tb"'
se_bad "a raw tab" "${UNSAFE}" $'/a\tb'
se_bad "an escaped newline" "${UNSAFE}" '"/a\nb"'
se_bad "a raw DEL" "${UNSAFE}" $'/a\x7fb'
se_bad "a next-line character (U+0085)" "${UNSAFE}" '"/a\Nb"'
se_bad "a raw C1 control" "${UNSAFE}" $'/a\xc2\x9bb'
se_bad "a line separator (U+2028)" "${UNSAFE}" '"/a\Lb"'
se_bad "a byte order mark" "${UNSAFE}" '"/a﻿b"'
se_bad "a noncharacter (U+FFFF)" "${UNSAFE}" '"/a￿b"'
check "yaml: an unreadable target is reported" "!|svc|a bind mount target|no closing quote" \
    "$(se_mounts $'      - type: bind\n        source: /s\n        target: "/t')"
check "yaml: a named volume is never reported" "" \
    "$(se_mounts $'      - type: volume\n        source: "bad\n        target: /t')"

# The plan carries an unreadable mount to the report, which says which one and
# why; the overlay leaves it out.
out="$( (new_install se-unread
         printf 'services:\n  arm-db:\n    volumes:\n      - type: bind\n        source: "/a\\tb"\n        target: /t\n' \
             | selinux_overlay_from_config armctl 2>&1) )"
has "selinux: an unreadable mount is named in a warning" \
    "arm-db: could not read the source for /t from the compose config (${UNSAFE}), so that mount is not labelled." "$out"
has "selinux: the warning says how to label it by hand" "sudo chcon -R -t container_file_t '<path>'" "$out"
has "selinux: an unreadable mount is left out of the overlay" $'\nservices: {}' "$out"

# The reader on real `docker compose config` output, both made from one file:
#   docker compose -f deploy/tests/fixtures/selinux-compose.yml config > <fixture>
# selinux-compose-config.yml is Compose 5.7.1's: it folds long paths in all
# three styles, and leaves out create_host_path when it is on.
# selinux-compose-config-2.40.yml is Compose 2.40.3's: nothing folded, and
# `create_host_path: true` written out. /ARMROOT is the test folder.
SE_REAL="${HERE}/fixtures/selinux-compose-config.yml"
SE_REAL_240="${HERE}/fixtures/selinux-compose-config-2.40.yml"
SE_MOVIES=$'Movies \xf0\x9f\x8e\xac with a long name and a backslash at the end\\'
out="$(sed 's|/ARMROOT|/R|g' "${SE_REAL}" | SELINUX_CHP_UNSTATED=1 selinux_bind_mounts | tr '\t' '|')"
has "real config: a folded plain source is read whole" \
    "arm-backend|/raw|0|1|-|/R/arm/raw/A folder name long enough that compose folds it/onto another line" "$out"
has "real config: a folded single-quoted source and a folded plain target are read whole" \
    "arm-backend|/media/a target folder with a name long enough that compose folds it|1|1|propagation=rslave|/R/arm/media/Films: a name with a colon and a space, so it is quoted" "$out"
has "real config: a folded double-quoted source with an escape and a trailing escaped backslash" \
    "arm-backend|/movies|0|1|-|/R/arm/media/${SE_MOVIES}" "$out"
has "real config: a path with a tab is reported, not read" "!|arm-backend|the source for /tab|${UNSAFE}" "$out"
lacks "real config: a folded command is not read as a mount" "not-a-mount" "$out"
check "real config: one line per bind mount" "7" "$(wc -l <<<"$out")"
# Compose 2.40 reads the media mount's bind: block (propagation alone) with
# create_host_path off, where Compose 5 has it on; everything else reads alike.
out240="$(sed 's|/ARMROOT|/R|g' "${SE_REAL_240}" | SELINUX_CHP_UNSTATED=0 selinux_bind_mounts | tr '\t' '|')"
check "real config, Compose 2.40: the same mounts, but the media one's create_host_path is off" \
    "$(sed 's/^\(arm-backend|\/media\/[^|]*|1|\)1|/\10|/' <<<"$out")" "${out240}"

# se_real_overlay <fixture> <unstated>: the overlay the writer makes from it,
# then a ---- line, then what the run printed.
se_real_overlay() {
    (
        new_install se-real
        mkdir -p "${ARM_DIR}/logs" "${ARM_DIR}/db" "${ARM_DIR}/raw/A folder name long enough that compose folds it/onto another line" \
            "${ARM_DIR}/media/Films: a name with a colon and a space, so it is quoted" "${ARM_DIR}/media/${SE_MOVIES}" \
            "${ARM_DIR}/raw/a folder with a tab"$'\t'"here"
        selinux_is_socket() { [[ "$1" == /var/run/docker.sock ]]; }
        selinux_label_type() { echo user_home_t; }
        selinux_fs_type() { echo ext2/ext3; }
        sed "s|/ARMROOT|${TMPROOT}/se-real|g" "$1" \
            | SELINUX_CHP_UNSTATED="$2" selinux_overlay_from_config armctl 2> "${TMPROOT}/se-real.err"
        echo ----
        cat "${TMPROOT}/se-real.err"
    )
}
out="$(se_real_overlay "${SE_REAL}" 1)"
A="${TMPROOT}/se-real/arm"
has "real config: the folded raw folder is labelled under its full path" \
    "        source: \"${A}/raw/A folder name long enough that compose folds it/onto another line\""$'\n        target: "/raw"\n        bind:\n          create_host_path: true\n          selinux: z' "$out"
lacks "real config: the media mount sets propagation, so it is not labelled" 'target: "/media/' "${out%%----*}"
has "real config: its folded quoted source is named whole in the hint" \
    "${A}/media/Films: a name with a colon and a space, so it is quoted is labelled user_home_t, which containers cannot use, and Compose cannot relabel it: it sets propagation: rslave," "$out"
has "real config: the escaped source is written back with its backslash escaped" \
    "        source: \"${A}/media/${SE_MOVIES}\\\""$'\n        target: "/movies"' "$out"
has "real config: the tab path is reported" "arm-backend: could not read the source for /tab" "$out"
has "real config: four folders are labelled" "labelling 4 bind-mounted path(s)" "$out"
has "real config: the backend still runs unlabelled for the socket" $'  arm-backend:\n    security_opt:\n      - label=disable' "$out"
out240="$(se_real_overlay "${SE_REAL_240}" 0)"
check "real config: Compose 2.40's output gives the same overlay as Compose 5's" "${out%%----*}" "${out240%%----*}"
has "real config, Compose 2.40: the media hint names both reasons" \
    "Compose cannot relabel it: its create_host_path is off and it sets propagation: rslave," "${out240}"

# The per-mount decision and the device rule, case by case.
check "selinux: action, inside on a Linux fs" "label" "$(selinux_mount_action 1 xfs user_home_t)"
check "selinux: action, inside on NFS" "hint" "$(selinux_mount_action 1 nfs nfs_t)"
check "selinux: action, inside on NFS mounted with context=" "skip" "$(selinux_mount_action 1 nfs container_file_t)"
check "selinux: action, outside and already usable" "skip" "$(selinux_mount_action 0 xfs container_file_t)"
check "selinux: action, a host without labels" "skip" "$(selinux_mount_action 0 xfs '')"
check "selinux: action, outside with another label" "hint" "$(selinux_mount_action 0 xfs user_home_t)"
check "selinux: action, inside but Compose cannot label it" "hint" "$(selinux_mount_action 1 xfs user_home_t 0)"
check "selinux: action, inside, Compose cannot label it, already usable" "skip" "$(selinux_mount_action 1 xfs container_file_t 0)"
se_never() { if selinux_never_label "$1" "$2"; then echo never; else echo maybe; fi; }
check "selinux: /dev/disk is never labelled" "never" "$(se_never /dev/disk ext4)"
check "selinux: /run trees are never labelled" "never" "$(se_never /run/udev tmpfs)"
check "selinux: anything on devtmpfs is never labelled" "never" "$(se_never /srv/x devtmpfs)"
check "selinux: /device-library is not /dev" "maybe" "$(se_never /device-library ext4)"

# The real probes, on this host. On a host without SELinux the label is empty;
# on one with it, a type.
check "selinux: the fs probe names the filesystem" "yes" "$( [[ -n "$(selinux_fs_type "${TMPROOT}")" ]] && echo yes || echo no )"
check "selinux: the label probe gives a type or nothing" "yes" \
    "$( [[ "$(selinux_label_type "${TMPROOT}")" =~ ^([a-z0-9_]+_t)?$ ]] && echo yes || echo no )"
check "selinux: a missing path has no label" "" "$(selinux_label_type "${TMPROOT}/no-such-path")"
: > "${TMPROOT}/plain-file"
check "selinux: a plain file is not a socket" "no" "$(selinux_is_socket "${TMPROOT}/plain-file" && echo yes || echo no)"
if command -v python3 >/dev/null 2>&1; then
    python3 -c 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "${TMPROOT}/real.sock"
    check "selinux: a real socket is a socket" "yes" "$(selinux_is_socket "${TMPROOT}/real.sock" && echo yes || echo no)"
fi
check "selinux: an unknown boolean is off" "no" "$(selinux_bool_on arm_no_such_boolean && echo yes || echo no)"

# The mode switch and detection.
se_mode() {  # se_mode <case> <.env line> <docker info stdout, or FAIL>
    (
        new_install "$1"
        printf '%s\n' "$2" > "${ENV_FILE}"
        info="$3"
        docker() { [[ "${info}" == FAIL ]] && return 1; printf '%s\n' "${info}"; }
        if selinux_labels_needed 2>/dev/null; then echo yes; else echo no; fi
    )
}
check "selinux: auto follows docker info (selinux)" "yes" "$(se_mode sm1 '' '["name=seccomp,profile=builtin","name=selinux"]')"
check "selinux: auto follows docker info (no selinux)" "no" "$(se_mode sm2 'ARM_SELINUX_LABELS=auto' '["name=seccomp,profile=builtin"]')"
check "selinux: auto follows docker info (Ubuntu, AppArmor)" "no" "$(se_mode sm2a '' '["name=apparmor","name=seccomp,profile=builtin","name=cgroupns"]')"
check "selinux: auto with docker unreachable is no" "no" "$(se_mode sm3 '' FAIL)"
check "selinux: off wins over docker" "no" "$(se_mode sm4 'ARM_SELINUX_LABELS=off' '["name=selinux"]')"
check "selinux: on wins over docker" "yes" "$(se_mode sm5 'ARM_SELINUX_LABELS=on' FAIL)"
# Docker reports SELinux here, so "yes" shows the unknown value fell back to
# auto (off would give "no").
check "selinux: an unknown value falls back to auto" "yes" "$(se_mode sm6 'ARM_SELINUX_LABELS=yes' '["name=selinux"]')"
out="$( (new_install sm7; printf 'ARM_SELINUX_LABELS=yes\n' > "${ENV_FILE}"; selinux_labels_mode) 2>&1 )"
has "selinux: an unknown value is named in a warning" "ignoring ARM_SELINUX_LABELS='yes' (use auto, on or off)" "$out"

# armctl: the overlay is on the compose command line only once it exists, and
# goes after the host overlay.
out="$( (new_install se-cmd; printf '%s\n' "${ARM_COMPOSE_CMD[*]}") )"
lacks "selinux: no overlay file, no -f for it" "selinux-overlay.yml" "$out"
out="$( (new_install se-cmd2; ensure_selinux_overlay_file "${SELINUX_OVERLAY}"
         use_env_file "${ENV_FILE}"; printf '%s\n' "${ARM_COMPOSE_CMD[*]}") )"
has "selinux: the overlay comes last, after the host overlay" "host-overlay.yml -f ${TMPROOT}/se-cmd2/arm/.armctl/selinux-overlay.yml" "$out"

# apply_selinux_labels: a host that never needed it gets no file; one that does
# gets the file, written from an emptied overlay, on the command line.
out="$( (new_install se-apply-no; selinux_labels_needed() { return 1; }; apply_selinux_labels
         [[ -e "${SELINUX_OVERLAY}" ]] && echo file || echo nofile) )"
check "selinux: not needed and never written: no file" "nofile" "$out"
out="$( (new_install se-apply-yes; mkdir -p "${ARM_DIR}/logs"; : > "${ENV_FILE}"
         selinux_labels_needed() { return 0; }
         selinux_label_type() { echo user_home_t; }
         printf 'stale\n' > "${SELINUX_OVERLAY}"
         compose() { [[ "$(cat "${SELINUX_OVERLAY}")" == "services: {}" ]] || echo "STALE INPUT" >&2
                     printf 'services:\n  arm-backend:\n    volumes:\n      - type: bind\n        source: %s/logs\n        target: /logs\n' "${ARM_DIR}"; }
         apply_selinux_labels 2>&1
         printf '%s\n' "${ARM_COMPOSE_CMD[*]}"
         echo "TMP=$( [[ -e "${SELINUX_OVERLAY}.tmp" ]] && echo left || echo none )"
         echo "OVERLAY:"; cat "${SELINUX_OVERLAY}") )"
lacks "selinux: the config is read with the overlay emptied" "STALE INPUT" "$out"
has "selinux: needed: the overlay is on the command line" "-f ${TMPROOT}/se-apply-yes/arm/.armctl/selinux-overlay.yml" "$out"
has "selinux: needed: the overlay labels the logs folder" $'target: "/logs"\n        bind:\n          create_host_path: true\n          selinux: z' "$out"
has "selinux: needed: the overlay file is replaced with the new one" \
    $'OVERLAY:\n# Generated by armctl (deploy/lib/selinux.sh). Do not edit: it is rewritten on every run.\nservices:' "$out"
lacks "selinux: needed: the old overlay is gone" "stale" "$out"
has "selinux: needed: no temporary file is left" "TMP=none" "$out"
out="$( (new_install se-apply-fail; : > "${ENV_FILE}"; printf 'stale\n' > "${SELINUX_OVERLAY}"
         selinux_labels_needed() { return 0; }
         compose() { return 1; }
         rc=0; apply_selinux_labels 2>&1 || rc=$?
         echo "rc=${rc}"
         echo "TMP=$( [[ -e "${SELINUX_OVERLAY}.tmp" ]] && echo left || echo none )"
         echo "OVERLAY=$(cat "${SELINUX_OVERLAY}")") )"
has "selinux: an unreadable config fails the step" "rc=1" "$out"
has "selinux: an unreadable config is reported" "could not read the compose config" "$out"
has "selinux: an unreadable config leaves the overlay empty" "OVERLAY=services: {}" "$out"
has "selinux: an unreadable config leaves no temporary file" "TMP=none" "$out"
out="$( (new_install se-apply-off; printf 'old\n' > "${SELINUX_OVERLAY}"; selinux_labels_needed() { return 1; }
         apply_selinux_labels; cat "${SELINUX_OVERLAY}") )"
check "selinux: no longer needed: the overlay is emptied, not removed" "services: {}" "$out"
out="$( (new_install se-clear; printf 'old\n' > "${SELINUX_OVERLAY}"; selinux_clear_overlay "${SELINUX_OVERLAY}"
         cat "${SELINUX_OVERLAY}") )"
check "selinux: clearing an overlay empties it" "services: {}" "$out"
out="$( (new_install se-clear-none; selinux_clear_overlay "${SELINUX_OVERLAY}"
         [[ -e "${SELINUX_OVERLAY}" ]] && echo file || echo nofile) )"
check "selinux: clearing where there is no overlay creates none" "nofile" "$out"

# An upgrade runs go_live in a subshell. When go_live creates the overlay,
# finish_up must still see it on the compose command line.
# shellcheck disable=SC2016 # evaluated inside apply_case
out="$(apply_case apply-selinux '' 'apply_selinux_labels() { echo apply_selinux_labels >> "${log_file}"; selinux_empty_overlay "${SELINUX_OVERLAY}"; use_env_file "${ENV_FILE}"; }; published_url() { echo "FINISH ${ARM_COMPOSE_CMD[*]}" >> "${log_file}"; }')"
has "selinux: after an upgrade creates the overlay, finish_up uses it" "/.armctl/selinux-overlay.yml;" "$out"

# The overlay names the services of the release that wrote it. An upgrade, or a
# move back to an older release, reads it with the other release's compose
# files, where a service that release lacks makes every compose command fail.
# So it is emptied before the first one (select_up_services).
# shellcheck disable=SC2016 # evaluated inside apply_case
se_stale='printf "services:\n  arm-retired:\n    security_opt:\n      - label=disable\n" > "${SELINUX_OVERLAY}"
          select_up_services() { echo "SELECT_OVERLAY=$(tr "\n" " " < "${SELINUX_OVERLAY}")" >> "${log_file}"; }'
out="$(apply_case apply-se-stale '' "${se_stale}")"
has "selinux: an upgrade empties the old release's overlay before the first compose command" "SELECT_OVERLAY=services: {} ;" "$out"
has "selinux: the upgrade then completes" "rc=0;" "$out"
out="$(apply_case apply-se-back '' "${se_stale}" --to v3.0.0)"
has "selinux: a move back to an older release empties it the same way" "SELECT_OVERLAY=services: {} ;" "$out"
has "selinux: the move back completes" "rc=0;" "$out"
has "selinux: the move back reaches the older release" "CURRENT=releases/v3.0.0;" "$out"
# shellcheck disable=SC2016 # evaluated inside apply_case
out="$(apply_case apply-se-none '' 'select_up_services() { echo "SELECT_OVERLAY=$( [[ -e "${SELINUX_OVERLAY}" ]] && echo file || echo none )" >> "${log_file}"; }')"
has "selinux: an upgrade on a host with no overlay creates none" "SELECT_OVERLAY=none;" "$out"
out="$(apply_case apply-se-fail '' 'selinux_clear_overlay() { return 1; }')"
has "selinux: an overlay that cannot be emptied stops the upgrade" "rc=1;" "$out"
lacks "selinux: the stopped upgrade runs no compose step" "select_up_services" "$out"
has "selinux: the stopped upgrade says why" "could not empty ${TMPROOT}/apply-se-fail/arm/.armctl/selinux-overlay.yml" "$out"
has "selinux: the stopped upgrade leaves .env on the old release" "TAG=v3.1.0;" "$out"

# --- an overlay the settings have moved past ----------------------------------
# The overlay restates each source as it was when written. se_cfg prints the
# stack's config without it, as compose would after a later change: <raw> is
# /raw's source now (or `volume` for a named volume there), [ro] makes it
# read-only.
se_cfg() {
    local raw ro=""
    raw="$(printf '      - type: bind\n        source: %s\n        target: /raw\n' "$1")"
    if [[ "$1" == volume ]]; then raw=$'      - type: volume\n        source: raw\n        target: /raw'; fi
    if [[ "${2:-}" == ro ]]; then ro=$'\n        read_only: true'; fi
    cat <<EOF
name: armv3
services:
  arm-backend:
    image: arm-backend
    volumes:
${raw}${ro}
        bind:
          create_host_path: true
      - type: bind
        source: /var/run/docker.sock
        target: /var/run/docker.sock
      - type: bind
        source: '/a/it''s "quoted"'
        target: /quoted
  arm-db:
    image: postgres:18
    volumes:
      - type: bind
        source: /a/db
        target: /var/lib/postgresql
volumes:
  raw: {}
EOF
}
# The overlay an earlier run wrote, when /raw was /a/raw (SE_PLAN), and one
# from a release that still had arm-ripper-sr0 and an unlabelled arm-gone.
SE_PLAN=$'socket\tarm-backend\nlabel\tarm-backend\t/raw\t0\t1\t-\t/a/raw\nlabel\tarm-backend\t/quoted\t0\t1\t-\t/a/it\'s "quoted"\nlabel\tarm-db\t/var/lib/postgresql\t0\t1\t-\t/a/db'
SE_PLAN_OLD="${SE_PLAN}"$'\nlabel\tarm-ripper-sr0\t/etc/ssl/arm/arm-ca.crt\t1\t0\t-\t/a/certs/arm-ca.crt\nsocket\tarm-gone'
SE_OV="${TMPROOT}/drift-overlay.yml"; selinux_emit_overlay armctl <<<"${SE_PLAN}" > "${SE_OV}"
SE_OV_OLD="${TMPROOT}/drift-overlay-old.yml"; selinux_emit_overlay armctl <<<"${SE_PLAN_OLD}" > "${SE_OV_OLD}"
se_drift() { se_cfg "$@" | selinux_overlay_drift "${SE_OV}" | tr '\t' '|'; }
# se_file <text>: a file holding <text>, for an overlay the reader reads twice
# (a <(...) pipe would be empty the second time).
se_file() { local f; f="$(mktemp "${TMPROOT}/se-ov.XXXXXX")"; printf '%s\n' "$1" > "$f"; printf '%s' "$f"; }

check "selinux drift: an overlay that still matches reports nothing" "" "$(se_drift /a/raw)"
check "selinux drift: a moved source is reported with both paths" \
    "arm-backend|/raw|source is now /b/raw (the overlay has /a/raw)" "$(se_drift /b/raw)"
check "selinux drift: a mount that became read-only is reported" \
    "arm-backend|/raw|its read_only, create_host_path, propagation or recursive changed" "$(se_drift /a/raw ro)"
check "selinux drift: a bind mount that became a named volume is reported" \
    "arm-backend|/raw|no longer a bind mount" "$(se_drift volume)"
out="$(se_cfg /a/raw | selinux_overlay_drift "${SE_OV_OLD}" | tr '\t' '|')"
check "selinux drift: services the compose files no longer define are reported, once each" \
    $'arm-ripper-sr0|-|no longer defined\narm-gone|-|no longer defined' "$out"
check "selinux drift: an empty overlay never drifts" "" \
    "$(se_cfg /b/raw | selinux_overlay_drift "$(se_file 'services: {}')")"
# Compose versions print a short-form mount differently: 2.40 writes
# `create_host_path: true`, 5 prints `bind: {}`. An overlay written from either
# matches that output, and still matches when Compose is upgraded or
# downgraded between the run that wrote it and the next command.
se_db_cfg() {  # se_db_cfg <2.40|5>: one short-form mount, as that Compose prints it
    local bind=$'        bind:\n          create_host_path: true'
    if [[ "$1" == 5 ]]; then bind='        bind: {}'; fi
    printf 'services:\n  arm-db:\n    image: postgres:18\n    volumes:\n      - type: bind\n        source: /a/db\n        target: /var/lib/postgresql\n%s\n' "${bind}"
}
se_unstated() { if [[ "$1" == 5 ]]; then echo 1; else echo 0; fi; }
for wrote in 2.40 5; do
    ov="$(se_db_cfg "${wrote}" | SELINUX_CHP_UNSTATED="$(se_unstated "${wrote}")" selinux_bind_mounts \
        | awk '{ print "label\t" $0 }' | selinux_emit_overlay armctl)"
    for now in 2.40 5; do
        check "selinux drift: an overlay written on Compose ${wrote} matches Compose ${now}'s output" "" \
            "$(se_db_cfg "${now}" | SELINUX_CHP_UNSTATED="$(se_unstated "${now}")" selinux_overlay_drift "$(se_file "${ov}")")"
    done
done
# This PR's first writer left create_host_path out of a mount it was on for.
# Compose 5 reads that as on; Compose 2.40 would switch the mount off, so there
# the entry no longer matches and is left out.
ov=$'services:\n  arm-db:\n    volumes:\n      - type: bind\n        source: "/a/db"\n        target: "/var/lib/postgresql"\n        bind:\n          selinux: z'
check "selinux drift: an entry without create_host_path still matches on Compose 5" "" \
    "$(se_db_cfg 5 | SELINUX_CHP_UNSTATED=1 selinux_overlay_drift "$(se_file "${ov}")")"
check "selinux drift: on Compose 2.40 it would switch the folder's creation off" \
    "arm-db|/var/lib/postgresql|its read_only, create_host_path, propagation or recursive changed" \
    "$(se_db_cfg 2.40 | SELINUX_CHP_UNSTATED=0 selinux_overlay_drift "$(se_file "${ov}")" | tr '\t' '|')"

# selinux_overlay_without: what still matches keeps its label.
check "selinux without: nothing dropped gives the overlay back as written" \
    "$(cat "${SE_OV}")" "$(selinux_overlay_without "${SE_OV}" "" armctl)"
drift="$(se_cfg /b/raw | selinux_overlay_drift "${SE_OV_OLD}")"
out="$(selinux_overlay_without "${SE_OV_OLD}" "${drift}" armctl)"
check "selinux without: the moved and retired entries go, the rest stays as written" \
    "$(selinux_emit_overlay armctl <<<"$(grep -v $'\t/raw\t' <<<"${SE_PLAN}")")" "$out"
check "selinux without: the result reads back with no drift" "" \
    "$(se_cfg /b/raw | selinux_overlay_drift "$(se_file "$out")")"
all=$'arm-backend\t-\tx\narm-db\t-\tx'
check "selinux without: dropping everything leaves an empty overlay" \
    $'# Generated by armctl (deploy/lib/selinux.sh). Do not edit: it is rewritten on every run.\nservices: {}' \
    "$(selinux_overlay_without "${SE_OV}" "${all}" armctl)"
check "selinux: an empty overlay has no entries" "no" \
    "$(selinux_overlay_has_entries <(printf 'services: {}\n') && echo yes || echo no)"
check "selinux: a missing overlay has no entries" "no" \
    "$(selinux_overlay_has_entries "${TMPROOT}/no-such-overlay" && echo yes || echo no)"

# `armctl compose` reads the stack without the overlay, and when the overlay no
# longer matches, runs the command with a copy that leaves those entries out.
# The stub compose logs which file came last on every `config` it is asked
# for, and fails one that includes an overlay.
se_compose() {  # se_compose <case> <overlay plan, - for an empty one, '' for none> <raw source now> [compose rc]
    (
        new_install "$1"
        case "$2" in
            "") ;;
            -)  selinux_empty_overlay "${SELINUX_OVERLAY}" ;;
            *)  selinux_emit_overlay armctl <<<"$2" > "${SELINUX_OVERLAY}" ;;
        esac
        armctl_settings
        raw_now="$3" run_rc="${4:-0}" config_log="${TMPROOT}/$1-config.log"
        : > "${config_log}"
        current_uid() { echo 1000; }
        require_docker_ready() { :; }
        compose() {
            local last="${ARM_COMPOSE_CMD[${#ARM_COMPOSE_CMD[@]}-1]}"
            if [[ "$1" == config ]]; then
                echo "${last##*/}" >> "${config_log}"
                [[ "${last}" == *host-overlay.yml && "${raw_now}" != FAIL ]] || return 1
                se_cfg "${raw_now}"
                return 0
            fi
            echo "RUN $* WITH ${last##*/}"
            if [[ "${last}" != "${SELINUX_OVERLAY}" && "${last}" == *selinux-overlay.* ]]; then
                printf 'COPY:\n%s\n' "$(cat "${last}")"
            fi
            return "${run_rc}"
        }
        rc=0; ( armctl_main compose ps ) 2>"${TMPROOT}/$1.err" || rc=$?
        echo "rc=${rc}"
        printf 'STDERR:\n%s\n' "$(cat "${TMPROOT}/$1.err")"
        echo "CONFIG_READS=$(tr '\n' ' ' < "${config_log}")"
        echo "LEFT=$(find "${ARM_STATE_DIR}" -name 'selinux-overlay.*' ! -name selinux-overlay.yml | wc -l)"
        if [[ -f "${SELINUX_OVERLAY}" ]]; then printf 'OVERLAY:\n%s\n' "$(cat "${SELINUX_OVERLAY}")"; fi
    )
}
out="$(se_compose se-compose-none '' /a/raw)"
has "selinux compose: no overlay: the command runs as is" "RUN ps WITH host-overlay.yml" "$out"
has "selinux compose: no overlay: no extra config read" "CONFIG_READS=" "$out"
lacks "selinux compose: no overlay: nothing is said" "SELinux" "$out"
out="$(se_compose se-compose-empty - /a/raw)"
has "selinux compose: an empty overlay is used as is" "RUN ps WITH selinux-overlay.yml" "$out"
check "selinux compose: an empty overlay: no extra config read" "CONFIG_READS=" "$(grep '^CONFIG_READS=' <<<"$out")"
out="$(se_compose se-compose-ok "${SE_PLAN}" /a/raw)"
has "selinux compose: a matching overlay is used as is" "RUN ps WITH selinux-overlay.yml" "$out"
lacks "selinux compose: a matching overlay: nothing is said" "SELinux" "$out"
check "selinux compose: the stack is read once, without the overlay" "CONFIG_READS=host-overlay.yml " "$(grep '^CONFIG_READS=' <<<"$out")"
out="$(se_compose se-compose-moved "${SE_PLAN}" /b/raw)"
has "selinux compose: a moved folder is named in a warning" \
    "SELinux: ${TMPROOT}/se-compose-moved/arm/.armctl/selinux-overlay.yml no longer matches the compose files or .env; this command runs without these entries:" "$out"
has "selinux compose: the warning gives the entry and both paths" "arm-backend /raw: source is now /b/raw (the overlay has /a/raw)" "$out"
has "selinux compose: the warning names the command that rewrites it" "/armctl up' writes it again for the current settings." "$out"
lacks "selinux compose: the warning stays off stdout (armctl compose config | jq)" "source is now" "${out%%STDERR:*}"
lacks "selinux compose: none of the warning reaches stdout" "writes it again" "${out%%STDERR:*}"
has "selinux compose: the command runs with a copy" "RUN ps WITH selinux-overlay." "$out"
lacks "selinux compose: not with the overlay itself" "RUN ps WITH selinux-overlay.yml" "$out"
copy="$(sed -n '/^COPY:$/,/^rc=/p' <<<"$out")"
lacks "selinux compose: the copy leaves the moved folder out" "/a/raw" "$copy"
has "selinux compose: the copy keeps label=disable" $'  arm-backend:\n    security_opt:\n      - label=disable' "$copy"
has "selinux compose: the copy keeps what still matches" 'source: "/a/db"' "$copy"
has "selinux compose: the overlay itself is left as written" "OVERLAY:"$'\n'"$(cat "${SE_OV}")" "$out"
has "selinux compose: the copy is removed afterwards" "LEFT=0" "$out"
has "selinux compose: the command's status is kept" "rc=0" "$out"
out="$(se_compose se-compose-rc "${SE_PLAN}" /b/raw 3)"
has "selinux compose: a failing command's status is passed on" "rc=3" "$out"
has "selinux compose: the copy is removed after a failure too" "LEFT=0" "$out"
out="$(se_compose se-compose-noread "${SE_PLAN}" FAIL)"
has "selinux compose: an unreadable stack: the command runs as is, for compose to report" "RUN ps WITH selinux-overlay.yml" "$out"
lacks "selinux compose: an unreadable stack: no warning" "no longer matches" "$out"

exit "$fail"
