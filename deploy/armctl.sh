#!/usr/bin/env bash
# shellcheck disable=SC2034 # the settings assigned here are read by the sourced library and modules
# deploy/armctl.sh: the production launcher for ARM v3.
#
# Lives inside a release bundle at <arm>/.armctl/releases/<tag>/armctl.sh and
# is reached through the generated launcher <arm>/armctl, which exports ARM_DIR.
# The lifecycle functions it calls are the ones devtools/setup-dev.sh uses
# (deploy/lib/). See docs/developers/architecture/06-deployment.md.
set -euo pipefail

ARMCTL_RELEASE_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

armctl_usage() {
    cat <<'USAGE'
Usage: armctl <command> [options]

  install            configure this host and start ARM (re-run to change answers)
  up                 pull images, back up the database, (re)start the stack
  down               stop the stack and the rippers/transcoders it spawned
  upgrade            move to the latest stable release (or --version <tag>)
  compose <args...>  run any `docker compose` command against this install

  up and upgrade:
    --force          go ahead even while a rip or transcode is running (kills it)
    --no-backup      skip the database backup
    --no-pull        use the images already on this host; pull nothing
  down:
    --force          stop even while a rip or transcode is running (kills it)

  `armctl install --help` lists the install options.
USAGE
}

for _lib in common detect certs udev lifecycle selinux; do
    # shellcheck source=/dev/null
    source "${ARMCTL_RELEASE_DIR}/lib/${_lib}.sh"
done
for _mod in ui banner config docker nvidia offload pathlink flow; do
    # shellcheck source=/dev/null
    source "${ARMCTL_RELEASE_DIR}/install/${_mod}.sh"
done
unset _lib _mod

# Production output style. These replace the setup-dev defaults that
# lib/common.sh defines; the shared lifecycle functions print through them.
arm_say()  { printf '  %s\n' "$*"; }
# The library passes continuation lines with setup-dev's indentation; strip it
# and apply this style's.
arm_sub()  { local line="$1"; line="${line#"${line%%[![:space:]]*}"}"; printf '      %s\n' "${line}"; }
arm_warn() { printf '  ! %s\n' "$*" >&2; }
arm_err()  { printf 'ERROR: %s\n' "$*" >&2; }

current_uid() { id -u; }

# ARM records the installing user as the owner of the media files (PUID/PGID),
# and arm-data-init refuses PUID 0, so a root run can only produce a broken
# install.
refuse_root() {
    if [[ "$(current_uid)" -eq 0 ]]; then
        arm_err "do not run armctl as root or with sudo."
        arm_sub "ARM records the user who runs it as the owner of your media files, and root is not accepted."
        arm_sub "Run it as your normal user; it asks for sudo only when a step needs it."
        exit 1
    fi
}

# use_env_file <path>: the .env the stack is configured from. An upgrade points
# this at a candidate file until it switches over.
use_env_file() {
    ENV_FILE="$1"
    ARM_COMPOSE_CMD=(docker compose
        --project-directory "${ARM_PARENT_DIR}"
        --env-file "${ENV_FILE}"
        -f "${ARMCTL_RELEASE_DIR}/docker-compose.yml.example"
        -f "${ARMCTL_RELEASE_DIR}/docker-compose.release.yml"
        -f "${HOST_OVERLAY}")
    # Last, so its labels also cover the host overlay's raw and media mounts.
    # It exists only on a host that has needed it (apply_selinux_labels).
    if [[ -f "${SELINUX_OVERLAY:-}" ]]; then
        ARM_COMPOSE_CMD+=(-f "${SELINUX_OVERLAY}")
    fi
}

# The compose template writes its paths as ./arm/..., so compose runs from the
# folder that CONTAINS arm, and that folder must be named arm.
armctl_settings() {
    if [[ -z "${ARM_DIR:-}" ]]; then
        arm_err "ARM_DIR is not set. Run armctl through the launcher in your arm folder (for example ~/arm/armctl)."
        exit 1
    fi
    if [[ "$(basename "${ARM_DIR}")" != "arm" ]]; then
        arm_err "the install folder must be named 'arm' (got ${ARM_DIR})."
        exit 1
    fi
    ARM_PARENT_DIR="$(dirname "${ARM_DIR}")"
    ARM_STATE_DIR="${ARM_DIR}/.armctl"
    HOST_OVERLAY="${ARM_STATE_DIR}/host-overlay.yml"
    SELINUX_OVERLAY="${ARM_STATE_DIR}/selinux-overlay.yml"
    ARM_CERTS_DIR="${ARM_DIR}/certs"
    ARM_COMPOSE_CWD="${ARM_PARENT_DIR}"
    DB_SERVICE="arm-db"
    BACKEND_SERVICE="arm-backend"
    UI_SERVICE="arm-ui"
    RIPPER_ONLY=0
    FORCE=0
    NO_BACKUP=0
    NO_PULL=0
    PROFILE="full"
    ARMCTL_CMD="${ARMCTL_CMD:-${ARM_DIR}/armctl}"
    ARM_HINT_FORCE_CMD="${ARMCTL_CMD} up --force"
    ARM_HINT_IMAGES_READY="Images are pulled"
    ARM_HINT_LOGS_CMD="${ARMCTL_CMD} compose logs"
    ARM_HINT_RIPPER_ONLY="ripper-only profile"
    ARM_UDEV_MANAGED_BY="armctl (the ARM installer)"
    use_env_file "${ARM_STATE_DIR}/.env"
}

# One armctl command at a time per install. An upgrade hands the lock to the
# new release's armctl through ARMCTL_LOCK_HELD.
acquire_lock() {
    if [[ -n "${ARMCTL_LOCK_HELD:-}" ]]; then
        return 0
    fi
    mkdir -p "${ARM_STATE_DIR}"
    if ! command -v flock >/dev/null 2>&1; then
        arm_warn "flock not found; cannot guard against two armctl commands running at once"
        return 0
    fi
    exec 9>"${ARM_STATE_DIR}/lock"
    if ! flock -n 9; then
        arm_err "another armctl command is already running for ${ARM_DIR}. Wait for it to finish."
        exit 1
    fi
    export ARMCTL_LOCK_HELD=1
}

require_installed() {
    if [[ ! -f "${ENV_FILE}" ]]; then
        arm_err "no install found in ${ARM_DIR} (missing ${ENV_FILE}). Run: ${ARMCTL_CMD} install"
        exit 1
    fi
}

load_profile() {
    PROFILE="$(env_file_value ARMCTL_PROFILE)"
    PROFILE="${PROFILE:-full}"
    RIPPER_ONLY=0
    if [[ "${PROFILE}" == "ripper-only" ]]; then
        RIPPER_ONLY=1
    fi
}

# The services this host pulls and starts, one per line. select_up_services
# leaves UP_SERVICES empty when nothing is skipped.
stack_services() {
    # shellcheck disable=SC2153 # UP_SERVICES is filled by select_up_services in lib/lifecycle.sh
    if [[ ${#UP_SERVICES[@]} -gt 0 ]]; then
        printf '%s\n' "${UP_SERVICES[@]}"
    else
        compose config --services
    fi
}

pull_images() {
    if [[ "${NO_PULL}" -eq 1 ]]; then
        arm_say "skipping the image pull (--no-pull)"
        return 0
    fi
    local rc=0
    if [[ ${#UP_SERVICES[@]} -gt 0 ]]; then
        arm_say "pulling images: ${UP_SERVICES[*]}"
        compose pull "${UP_SERVICES[@]}" || rc=$?
    else
        arm_say "pulling images"
        compose pull || rc=$?
    fi
    if [[ "${rc}" -ne 0 ]]; then
        arm_err "the image pull failed."
        arm_sub "Nothing has been changed; the running stack is untouched."
        exit 1
    fi
}

# compose reports success for a pull that could not fetch an image when the
# service also has a build section (the dev template's services all do). So
# check that every image this host needs is really here before the guard, the
# backup or any removal.
verify_images_present() {
    local cfg svc img missing=()
    cfg="$(compose config)"
    while IFS= read -r svc; do
        [[ -n "${svc}" ]] || continue
        img="$(awk -v s="  ${svc}:" '$0 == s {f=1; next} f && /^  [a-z]/ {exit} f && /^    image:/ {print $2; exit}' <<<"${cfg}")"
        if [[ -z "${img}" ]]; then
            missing+=("${svc} (no release image is set for it)")
        elif ! docker image inspect "${img}" >/dev/null 2>&1; then
            missing+=("${svc} (${img})")
        fi
    done < <(stack_services)
    if [[ ${#missing[@]} -eq 0 ]]; then
        return 0
    fi
    arm_err "these images are not on this host after the pull:"
    for svc in "${missing[@]}"; do
        arm_sub "${svc}"
    done
    arm_sub "Nothing has been changed; the running stack is untouched."
    # Name the live .env: during an upgrade ENV_FILE is the throwaway candidate.
    arm_sub "Check the network and ARM_IMAGE_TAG in ${ARM_STATE_DIR}/.env, then run the command again."
    exit 1
}

# SELinux (lib/selinux.sh): on a host whose Docker labels containers, write the
# overlay that labels the mounts under ${ARM_DIR} and runs the backend (it
# mounts the Docker socket) with label=disable, and put it on the compose
# command line (use_env_file adds it once the file exists).
apply_selinux_labels() {
    selinux_apply "${SELINUX_OVERLAY}" armctl use_env_file "${ENV_FILE}"
}

# Remove what the backend spawned, start from the pulled images, and bring the
# rippers back. Everything before this point leaves the running stack alone.
# The SELinux overlay is written here, against the release and .env that are
# about to start (after an upgrade's switch, not before it).
go_live() {
    local started_before
    apply_selinux_labels
    started_before="$(backend_started_at)"
    remove_spawned_containers --preserve-iso
    remove_retired_services
    arm_say "starting the stack"
    if [[ ${#UP_SERVICES[@]} -gt 0 ]]; then
        compose up -d --no-build "${UP_SERVICES[@]}"
    else
        compose up -d --no-build
    fi
    restart_ui_for_new_leaf
    respawn_rippers_if_needed "${started_before}"
}

# Same order as devtools/setup-dev.sh `up`, with a pull in place of the build.
stack_up() {
    select_up_services
    pull_images
    verify_images_present
    guard_running_spawned
    refresh_arm_gpus
    refresh_ui_leaf
    backup_db
    go_live
}

finish_up() {
    local ui_url
    wait_for_backend
    ui_url="$(published_url "${UI_SERVICE}" 443)"
    ui_url="${ui_url:-https://localhost:8081}"
    arm_say "stack is up; ${HEALTH_RESULT}"
    arm_say "open ${ui_url}"
}

# linked_release: the release the `current` link names (empty when there is no
# link). It names the same release as .env's ARM_IMAGE_TAG unless an upgrade
# stopped in the middle of the switch.
linked_release() {
    local link
    link="$(readlink "${ARM_STATE_DIR}/current" 2>/dev/null || true)"
    printf '%s' "${link##*/}"
}

# An upgrade that stopped between repointing `current` and replacing .env
# leaves the new release's compose files with the old release's image pins.
# Starting that mix is wrong; `armctl upgrade --version <linked>` finishes the
# switch. A plain `armctl upgrade` could resolve another release and revert.
refuse_half_switch() {
    local tag linked
    tag="$(env_file_value ARM_IMAGE_TAG)"
    linked="$(linked_release)"
    if [[ -n "${tag}" && -n "${linked}" && "${tag}" != "${linked}" ]]; then
        arm_err "an upgrade stopped part way: ${ENV_FILE} names ${tag}, but ${ARM_STATE_DIR}/current points at ${linked}."
        arm_sub "Nothing was started. Run '${ARMCTL_CMD} upgrade --version ${linked}' to finish the switch, then '${ARMCTL_CMD} up' if it is not running."
        exit 1
    fi
}

cmd_up() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --force)     FORCE=1 ;;
            --no-backup) NO_BACKUP=1 ;;
            --no-pull)   NO_PULL=1 ;;
            *) arm_err "unknown option for up: $1"; exit 2 ;;
        esac
        shift
    done
    require_installed
    refuse_half_switch
    load_profile
    warn_raw_network_fs "$(env_file_value ARM_HOST_RAW_PATH)"
    ARM_HINT_FORCE_CMD="${ARMCTL_CMD} up --force"
    ARM_HINT_IMAGES_READY="Images are pulled"
    stack_up
    finish_up
}

cmd_down() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --force) FORCE=1 ;;
            *) arm_err "unknown option for down: $1"; exit 2 ;;
        esac
        shift
    done
    require_installed
    ARM_HINT_FORCE_CMD="${ARMCTL_CMD} down --force"
    ARM_HINT_IMAGES_READY="The stack is still running"
    guard_running_spawned
    remove_spawned_containers
    remove_retired_services
    arm_say "stopping the stack"
    compose down
}

# compose_without_selinux <args...>: compose as this install runs it, minus the
# SELinux overlay. use_env_file builds the command into this function's locals.
compose_without_selinux() {
    local SELINUX_OVERLAY="" ARM_COMPOSE_CMD=()
    use_env_file "${ENV_FILE}"
    compose "$@"
}

# `armctl compose <args...>`: any compose command against this install. The
# SELinux overlay is the one the last `up` or upgrade wrote. When .env or the
# host overlay has changed since, its entries that no longer match are left out
# of this command (lib/selinux.sh), so it cannot start a container on a folder
# from before the change. The command gets a copy without them; the overlay
# itself is not rewritten, since this command runs without the lock.
cmd_compose() {
    local base drift=""
    require_installed
    if selinux_overlay_has_entries "${SELINUX_OVERLAY}" \
        && [[ "${ARM_COMPOSE_CMD[${#ARM_COMPOSE_CMD[@]}-1]}" == "${SELINUX_OVERLAY}" ]]; then
        # Once here, so the reads below share the answer.
        selinux_compose_style
        if base="$(compose_without_selinux config 2>/dev/null)"; then
            drift="$(selinux_overlay_drift "${SELINUX_OVERLAY}" <<<"${base}")"
        fi
    fi
    if [[ -n "${drift}" ]]; then
        selinux_drift_warning "${SELINUX_OVERLAY}" "${drift}" "this command runs without these entries" "${ARMCTL_CMD} up"
        ARMCTL_COMPOSE_OVERLAY="$(mktemp "${ARM_STATE_DIR}/selinux-overlay.XXXXXX")"
        trap 'rm -f "${ARMCTL_COMPOSE_OVERLAY}"' EXIT
        selinux_overlay_without "${SELINUX_OVERLAY}" "${drift}" armctl > "${ARMCTL_COMPOSE_OVERLAY}"
        ARM_COMPOSE_CMD[${#ARM_COMPOSE_CMD[@]}-1]="${ARMCTL_COMPOSE_OVERLAY}"
    fi
    compose "$@"
}

# Its own function so tests can replace it: `exec` cannot be stubbed. The
# lock (fd 9) and ARMCTL_LOCK_HELD pass to the new process.
run_new_release() {
    exec "$@"
}

# Remove every release folder except the ones named.
prune_releases() {
    local dir name keep k
    for dir in "${ARM_STATE_DIR}/releases"/*/; do
        [[ -d "${dir}" ]] || continue
        name="$(basename "${dir}")"
        keep=0
        for k in "$@"; do
            if [[ "${name}" == "${k}" ]]; then
                keep=1
            fi
        done
        if [[ "${keep}" -eq 0 ]]; then
            rm -rf "${ARM_STATE_DIR}/releases/${name}"
        fi
    done
}

after_switch_failure() {
    local from="$1" to="$2"
    arm_err "the stack was switched to ${to}, but it did not start cleanly or the backend did not become healthy."
    arm_sub "The install is now on ${to}. It was not rolled back, because database migrations cannot be reversed."
    if [[ -n "${BACKUP_FILE:-}" ]]; then
        arm_sub "Database backup from before the switch: ${BACKUP_FILE}"
    elif [[ "${NO_BACKUP}" -eq 1 ]]; then
        arm_sub "No database backup was taken (--no-backup)."
    else
        arm_sub "No database backup was taken in this run (the database was not running)."
    fi
    arm_sub "Previous release kept at: ${ARM_STATE_DIR}/releases/${from}"
    arm_sub "Logs: ${ARMCTL_CMD} compose logs ${BACKEND_SERVICE}"
    arm_sub "Once the cause is fixed, try the start again with: ${ARMCTL_CMD} up"
    arm_sub "To go back by hand, see 'Rolling back' on the Upgrading page of the ARM docs."
}

# link_current <target>: point .armctl/current at <target> in one step. The new
# link is made under a temporary name and renamed over the old one, so
# `current` always names a release.
link_current() {
    local tmp="${ARM_STATE_DIR}/current.new"
    rm -f "${tmp}" || return 1
    ln -s "$1" "${tmp}" || return 1
    if ! mv -T "${tmp}" "${ARM_STATE_DIR}/current"; then
        rm -f "${tmp}"
        return 1
    fi
}

# switch_release <from> <to> <candidate env> <live env>: repoint `current`
# first, then replace .env. If the run stops between the two, .env still names
# <from> while `current` names <to>, and `armctl upgrade` (now run from <to>)
# sees the mismatch and finishes the upgrade. Every step is checked, so this is
# safe in a conditional context.
switch_release() {
    local from="$1" to="$2" env_next="$3" live_env="$4" old_link env_tag
    old_link="$(readlink "${ARM_STATE_DIR}/current" 2>/dev/null || true)"
    if ! link_current "releases/${to}"; then
        arm_err "could not point ${ARM_STATE_DIR}/current at ${to}; the install is still on ${from}"
        return 1
    fi
    if mv "${env_next}" "${live_env}"; then
        return 0
    fi
    if [[ "${old_link}" == "releases/${to}" ]]; then
        # A run that finishes an interrupted switch: `current` already named
        # <to> before this run, so there is nothing to put back.
        arm_err "could not replace ${live_env}; it still names ${from}, while ${ARM_STATE_DIR}/current points at ${to}."
        arm_sub "Nothing was started. Run '${ARMCTL_CMD} upgrade --version ${to}' again to finish the upgrade."
    elif [[ -n "${old_link}" ]] && link_current "${old_link}"; then
        env_tag="$(sed -nE 's/^ARM_IMAGE_TAG=(.*)$/\1/p' "${live_env}" 2>/dev/null | tail -n 1)"
        if [[ -z "${env_tag}" || "${env_tag}" == "${from}" ]]; then
            arm_err "could not replace ${live_env}; the install is still on ${from}"
        else
            # A run that was setting `current` back to .env's release: the
            # install is still half-switched, as it was before this run.
            arm_err "could not replace ${live_env}; the install is still half-switched: ${live_env} names ${env_tag}, ${ARM_STATE_DIR}/current names ${from}."
            arm_sub "Nothing was started. Run '${ARMCTL_CMD} upgrade --version ${to}' again once the cause is fixed."
        fi
    else
        arm_err "could not replace ${live_env}, and could not point ${ARM_STATE_DIR}/current back at ${from}."
        arm_sub "Run '${ARMCTL_CMD} upgrade --version ${to}' again to finish the upgrade."
    fi
    return 1
}

# version_older <a> <b>: true when release tag a is older than b. A leading v
# is ignored, cores compare with sort -V, and a pre-release of a core
# (v3.1.0-rc1) is older than the core itself (v3.1.0).
version_older() {
    local a="${1#v}" b="${2#v}" a_core b_core a_pre="" b_pre="" lower
    a_core="${a%%-*}"; b_core="${b%%-*}"
    [[ "${a}" == *-* ]] && a_pre="${a#*-}"
    [[ "${b}" == *-* ]] && b_pre="${b#*-}"
    if [[ "${a_core}" != "${b_core}" ]]; then
        lower="$(printf '%s\n%s\n' "${a_core}" "${b_core}" | sort -V | head -n 1)"
        [[ "${lower}" == "${a_core}" ]]
        return
    fi
    # Same core: a release outranks any of its pre-releases.
    if [[ -z "${a_pre}" ]]; then
        return 1
    fi
    if [[ -z "${b_pre}" ]]; then
        return 0
    fi
    [[ "${a_pre}" != "${b_pre}" ]] || return 1
    lower="$(printf '%s\n%s\n' "${a_pre}" "${b_pre}" | sort -V | head -n 1)"
    [[ "${lower}" == "${a_pre}" ]]
}

# Runs in the release that is currently installed: pick the target, download
# and verify its bundle, then let the NEW release's armctl do the upgrade.
cmd_upgrade() {
    local version="" bundle="" pass=() current target repo new_dir linked from
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --version)
                if [[ $# -lt 2 ]]; then arm_err "--version needs a release tag"; exit 2; fi
                if [[ ! "$2" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
                    arm_err "'$2' is not a valid release tag. Nothing was changed."; exit 2
                fi
                version="$2"; shift 2 ;;
            --bundle)
                if [[ $# -lt 2 ]]; then arm_err "--bundle needs a file"; exit 2; fi
                bundle="$2"; shift 2 ;;
            --force|--no-backup|--no-pull) pass+=("$1"); shift ;;
            *) arm_err "unknown option for upgrade: $1"; exit 2 ;;
        esac
    done
    require_installed
    if [[ -n "${bundle}" && -z "${version}" ]]; then
        arm_err "--bundle needs --version <tag>, the release the bundle is for"
        exit 2
    fi
    # The bootstrap's release lookup and bundle fetch, from this release's copy.
    # shellcheck source=/dev/null
    ARM_INSTALL_SOURCE_ONLY=1 source "${ARMCTL_RELEASE_DIR}/install.sh"
    repo="$(env_file_value ARMCTL_RELEASE_REPO)" || exit 1
    if [[ -n "${repo}" ]]; then
        ARM_RELEASE_REPO="${repo}"
    fi
    current="$(env_file_value ARM_IMAGE_TAG)" || exit 1
    if [[ -n "${version}" ]]; then
        target="${version}"
    else
        target="$(bootstrap_resolve_tag)" || exit 1
    fi
    # Never move to an older release by default: its backend cannot run on a
    # database a newer one has migrated. --version is the explicit way.
    if [[ -z "${version}" ]] && version_older "${target}" "${current}"; then
        arm_err "the latest stable release, ${target}, is older than the installed ${current}. Nothing was changed."
        arm_sub "To move to it anyway, run: ${ARMCTL_CMD} upgrade --version ${target}"
        arm_sub "An older release may not run on a database that a newer one has already migrated."
        exit 1
    fi
    new_dir="${ARM_STATE_DIR}/releases/${target}"
    linked="$(linked_release)"
    if [[ -n "${linked}" && "${linked}" != "${current}" ]]; then
        arm_warn "found an unfinished upgrade: ${ENV_FILE} names ${current}, but ${ARM_STATE_DIR}/current points at ${linked}"
        # The upgrade is run again from the release that is not the target.
        if [[ "${target}" == "${current}" ]]; then
            from="${linked}"
            # Nothing was started with the two halves disagreeing, so pointing
            # `current` at .env's release is safe, whichever one is newer.
            arm_say "pointing current back at ${target}, the release ${ENV_FILE} names"
        else
            from="${current}"
            arm_say "running the upgrade to ${target} again to finish it"
        fi
        # The target's bundle is already here when the stop came after the
        # fetch; do not replace the folder this command may be running from.
        if [[ ! -f "${new_dir}/armctl.sh" || "$(cat "${new_dir}/VERSION" 2>/dev/null || true)" != "${target}" ]]; then
            bootstrap_fetch_bundle "${target}" "${new_dir}" "${bundle}"
        elif [[ -n "${bundle}" ]]; then
            arm_err "--bundle is not used: ${new_dir} is already unpacked from the interrupted upgrade. Nothing was changed."
            arm_sub "Run the command again without --bundle to finish with that copy."
            exit 2
        fi
    else
        if [[ "${target}" == "${current}" ]]; then
            arm_say "already on ${current}; nothing to upgrade"
            return 0
        fi
        from="${current}"
        arm_say "upgrading ${current} to ${target}"
        bootstrap_fetch_bundle "${target}" "${new_dir}" "${bundle}"
    fi
    run_new_release "${new_dir}/armctl.sh" apply-upgrade --from "${from}" --to "${target}" "${pass[@]+"${pass[@]}"}"
}

# Runs in the NEW release, for an upgrade and for a move back to an older
# release alike. Everything up to "The switch" works on a candidate .env and
# leaves the running containers exactly as they were. It does empty the
# SELinux overlay first (see below).
cmd_apply_upgrade() {
    local from="" to="" live_env env_next rc
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --from)      from="$2"; shift 2 ;;
            --to)        to="$2"; shift 2 ;;
            --force)     FORCE=1; shift ;;
            --no-backup) NO_BACKUP=1; shift ;;
            --no-pull)   NO_PULL=1; shift ;;
            *) arm_err "unknown option for apply-upgrade: $1"; exit 2 ;;
        esac
    done
    if [[ -z "${from}" || -z "${to}" ]]; then
        arm_err "apply-upgrade is run by 'armctl upgrade'; do not call it directly"
        exit 2
    fi
    require_installed
    load_profile
    ARM_HINT_FORCE_CMD="${ARMCTL_CMD} upgrade --force"
    ARM_HINT_IMAGES_READY="The new images are pulled"

    # The SELinux overlay names the services of the release that wrote it. Read
    # with this release's compose files, a service this one does not have would
    # make every compose command fail, so it is emptied before the first one.
    # go_live writes it again for this release after the switch; until then the
    # running containers keep their labels, and so do the folders on disk.
    selinux_clear_overlay "${SELINUX_OVERLAY}" || { arm_err "could not empty ${SELINUX_OVERLAY}"; exit 1; }

    # The candidate .env: the live one, plus any settings this release adds,
    # with every image pinned to the new release.
    live_env="${ENV_FILE}"
    env_next="${ARM_STATE_DIR}/.env.next"
    # Each step is checked on its own so a failure stops the upgrade even when
    # this function is called from an `if` or `||` (errexit is off there).
    rm -f "${env_next}" || exit 1
    cp -p "${live_env}" "${env_next}" || { arm_err "could not copy ${live_env}"; exit 1; }
    env_merge_new_keys "${ARMCTL_RELEASE_DIR}/.env.example" "${env_next}" || { rm -f "${env_next}"; arm_err "could not merge new settings into the candidate .env"; exit 1; }
    write_image_pins "${to}" "${env_next}" || { rm -f "${env_next}"; arm_err "could not pin the new images in the candidate .env"; exit 1; }
    use_env_file "${env_next}"

    select_up_services
    pull_images
    verify_images_present
    guard_running_spawned
    refresh_arm_gpus
    refresh_ui_leaf
    backup_db

    # The switch. From here the install is on the new release.
    switch_release "${from}" "${to}" "${env_next}" "${live_env}" || exit 1
    use_env_file "${live_env}"
    arm_say "switched to ${to}"

    # errexit is ignored in any conditional context (if, !, && or ||), so each
    # step runs as a standalone subshell with errexit on and its status is read
    # afterwards: the first failing command inside stops the step.
    set +e
    ( set -e; go_live )
    rc=$?
    # go_live ran in a subshell: if it created the SELinux overlay, put it on
    # this shell's compose command line too, so finish_up sees the same stack.
    use_env_file "${live_env}"
    if [[ "${rc}" -eq 0 ]]; then
        ( set -e; finish_up )
        rc=$?
    fi
    set -e
    if [[ "${rc}" -ne 0 ]]; then
        after_switch_failure "${from}" "${to}"
        exit 1
    fi
    prune_releases "${to}" "${from}"
    arm_say "upgrade to ${to} complete"
}

armctl_main() {
    local cmd="${1:-help}"
    if [[ $# -gt 0 ]]; then
        shift
    fi
    case "${cmd}" in
        -h|--help|help) armctl_usage; return 0 ;;
    esac
    refuse_root
    armctl_settings
    ARMCTL_ARGV=("${cmd}" "$@")
    case "${cmd}" in
        install) cmd_install "$@" ;;
        up)      require_docker_ready; acquire_lock; cmd_up "$@" ;;
        down)    require_docker_ready; acquire_lock; cmd_down "$@" ;;
        upgrade)       require_docker_ready; acquire_lock; cmd_upgrade "$@" ;;
        apply-upgrade) require_docker_ready; acquire_lock; cmd_apply_upgrade "$@" ;;
        compose) require_docker_ready; cmd_compose "$@" ;;
        *)       arm_err "unknown command: ${cmd}"; armctl_usage >&2; exit 2 ;;
    esac
}

# Test seam: lets deploy/tests/test-armctl.sh source the functions above
# without running a command. The sourced-ness check makes a leaked env var
# harmless when the script is executed.
[[ -n "${ARMCTL_SOURCE_ONLY:-}" && "${BASH_SOURCE[0]}" != "$0" ]] && return 0

armctl_main "$@"
