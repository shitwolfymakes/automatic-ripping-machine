#!/usr/bin/env bash
# shellcheck disable=SC2034 # the answers assigned here are read by other sourced modules
# deploy/install/config.sh: profile, storage locations, .env, image pins and
# the generated host overlay. Sourced by deploy/armctl.sh; needs deploy/lib/*
# and deploy/install/ui.sh loaded first.

ARM_IMAGE_PREFIX_DEFAULT="docker.io/automaticrippingmachine"
# The release this run pins. The install flow sets it from the bundle's VERSION.
ARM_IMAGE_TAG_DEFAULT=""

# Answers from flags (empty = not given) and the resolved answers.
PROFILE_ARG=""
RAW_ARG=""
MEDIA_ARG=""
ISO_ARG=""
STAGING_ARG=""
IMAGE_PREFIX_ARG=""
RAW_PATH=""
MEDIA_PATH=""
ISO_PATH=""
STAGING_PATH=""

valid_profile() {
    [[ "$1" == full || "$1" == ripper-only || "$1" == offload ]]
}

# Sets PROFILE and RIPPER_ONLY. Order: the --profile flag, then (with no
# terminal) the saved profile or `full`, then a prompt defaulting to the saved
# profile.
choose_profile() {
    local saved reply def
    saved="$(env_file_value ARMCTL_PROFILE)"
    if [[ -n "${saved}" ]] && ! valid_profile "${saved}"; then
        warnline "ignoring the saved ARMCTL_PROFILE '${saved}' in ${ENV_FILE}: it must be full, ripper-only or offload" >&2
        saved=""
    fi
    if [[ -n "${PROFILE_ARG}" ]]; then
        valid_profile "${PROFILE_ARG}" || err "--profile must be full, ripper-only or offload (got '${PROFILE_ARG}')"
        PROFILE="${PROFILE_ARG}"
    elif [[ ! -t 0 ]]; then
        PROFILE="${saved:-full}"
    else
        def="${saved:-full}"
        printf '  How will this host be used?\n'
        printf '    1) full         rip and transcode on this host\n'
        printf '    2) ripper-only  rip here, never transcode here\n'
        printf '    3) offload      rip here, transcode on another host over ssh\n'
        while true; do
            read -rp "  Choice [${def}]: " reply
            case "${reply:-${def}}" in
                1|full)        PROFILE=full; break ;;
                2|ripper-only) PROFILE="ripper-only"; break ;;
                3|offload)     PROFILE=offload; break ;;
                *) printf '    ! enter 1, 2 or 3\n' >&2 ;;
            esac
        done
    fi
    RIPPER_ONLY=0
    if [[ "${PROFILE}" == ripper-only ]]; then
        RIPPER_ONLY=1
    fi
    okline "profile: ${PROFILE}"
}

# A storage folder must be a full path, and free of the characters that the
# overlay's "host:container" mount syntax or an unquoted .env value cannot
# carry. Spaces are fine.
valid_storage_path() {
    [[ "$1" == /* ]] || return 1
    case "$1" in
        *$'\n'*|*:*|*\"*|*\$*|*\#*|*\\*|*\'*) return 1 ;;
    esac
    return 0
}

# pick_storage <label> <flag value> <env key> <default>: print the folder to
# use. Order: the flag, then (with no terminal) the saved answer or the
# default, then a prompt.
pick_storage() {
    local label="$1" arg="$2" key="$3" def="$4" saved reply
    saved="$(env_file_value "${key}")"
    # .env.example ships these keys as ${PWD}/arm/...; that is not an answer.
    if [[ "${saved}" != /* ]]; then
        saved=""
    elif ! valid_storage_path "${saved}"; then
        # stderr: this function's stdout is the answer.
        warnline "ignoring the saved ${key}='${saved}' in ${ENV_FILE}: it must be a full path without : \" \$ # \\ or quote characters" >&2
        saved=""
    fi
    def="${saved:-${def}}"
    if [[ -n "${arg}" ]]; then
        valid_storage_path "${arg}" \
            || err "the folder for ${label} must be a full path starting with / and without : \" \$ # \\ or quote characters (got '${arg}')"
        printf '%s' "${arg}"
        return 0
    fi
    if [[ ! -t 0 ]]; then
        printf '%s' "${def}"
        return 0
    fi
    while true; do
        read -rp "  Folder for ${label} [${def}]: " reply
        reply="${reply:-${def}}"
        # Empty only when the default is: an empty default is a valid answer.
        if [[ -z "${reply}" ]] || valid_storage_path "${reply}"; then
            printf '%s' "${reply}"
            return 0
        fi
        printf '    ! enter a full path starting with / and without : " $ # \\ or quote characters\n' >&2
    done
}

# Create the folder if needed and make sure this user can write to it. Folders
# inside the arm folder get the setgid, group-writable mode the stack expects;
# a folder the user pointed us at elsewhere is theirs, so its mode is left alone.
prepare_storage() {
    local dir="$1"
    if [[ ! -d "${dir}" ]]; then
        mkdir -p "${dir}" 2>/dev/null \
            || err "cannot create ${dir}. Create it yourself, writable by $(id -un), then run the installer again."
    fi
    [[ -w "${dir}" ]] \
        || err "${dir} is not writable by $(id -un). Fix its ownership or choose another folder, then run the installer again."
    if [[ "${dir}" == "${ARM_DIR}/"* ]]; then
        chmod 2775 "${dir}"
    fi
}

# The host folder mounted at /staging: the chosen one, else `.staging` inside
# raw, the same default the backend computes.
staging_host_path() {
    printf '%s' "${STAGING_PATH:-${RAW_PATH}/.staging}"
}

# A chosen staging folder must exist before the stack starts, or Docker creates
# it as root and the backend cannot write to it. The default, `.staging` inside
# raw, is reached through /raw and the backend creates it.
prepare_staging() {
    [[ -n "${STAGING_PATH}" ]] || return 0
    prepare_storage "${STAGING_PATH}"
}

# The ISO library is only ever read (the backend mounts it read-only), so unlike
# the other folders it need not be writable: a read-only NAS share is fine.
prepare_iso_library() {
    local dir="$1"
    if [[ ! -d "${dir}" ]]; then
        mkdir -p "${dir}" 2>/dev/null \
            || err "cannot create ${dir}. Create it yourself, readable by $(id -un), then run the installer again."
    fi
    [[ -r "${dir}" && -x "${dir}" ]] \
        || err "${dir} is not readable by $(id -un). Fix its permissions or choose another folder, then run the installer again."
}

choose_storage() {
    if [[ -z "${RAW_ARG}" && -t 0 ]]; then
        printf '  Raw rips are written once and then read back in full, so put them on the\n'
        printf '  fastest local disk you have. Finished media can live on a NAS.\n'
    fi
    RAW_PATH="$(pick_storage "raw rips" "${RAW_ARG}" ARM_HOST_RAW_PATH "${ARM_DIR}/raw")"
    MEDIA_PATH="$(pick_storage "finished media" "${MEDIA_ARG}" ARM_HOST_MEDIA_PATH "${ARM_DIR}/media")"
    ISO_PATH="$(pick_storage "ISO library" "${ISO_ARG}" ARM_HOST_ISO_LIBRARY_PATH "${ARM_DIR}/iso-library")"
    STAGING_PATH="$(pick_storage "staging (empty = <raw>/.staging)" "${STAGING_ARG}" ARM_HOST_STAGING_PATH "")"
    require_offload_staging
    prepare_storage "${RAW_PATH}"
    warn_raw_network_fs "${RAW_PATH}"
    prepare_storage "${MEDIA_PATH}"
    prepare_iso_library "${ISO_PATH}"
    prepare_staging
    okline "raw rips:       ${RAW_PATH}"
    okline "finished media: ${MEDIA_PATH}"
    okline "ISO library:    ${ISO_PATH}"
    okline "staging:        $(staging_host_path)"
}

# A remote transcoder reads staged tracks from storage it shares with this
# host, and cannot reach this host's raw folder, so offload needs a staging
# folder, and one outside raw.
require_offload_staging() {
    [[ "${PROFILE}" == offload ]] || return 0
    [[ -n "${STAGING_PATH}" ]] \
        || err "the offload profile needs a staging folder on storage shared with the transcode host: pass --staging-path <dir>"
    case "${STAGING_PATH%/}/" in
        "${RAW_PATH%/}/"*)
            err "the offload profile needs a staging folder outside the raw folder ${RAW_PATH}: the transcode host never sees raw" ;;
    esac
}

# env_merge_new_keys <example> <env>: append every KEY=value line of the
# example whose key the env file does not have yet. This is how a setting
# introduced by a newer release gets its default on re-run and on upgrade.
env_merge_new_keys() {
    local example="$1" env="$2" line key
    while IFS= read -r line; do
        [[ "${line}" =~ ^[A-Z][A-Z0-9_]*= ]] || continue
        key="${line%%=*}"
        if ! grep -q "^${key}=" "${env}"; then
            printf '%s\n' "${line}" >> "${env}"
        fi
    done < "${example}"
}

# write_image_pins <tag> [env file]: pin every image to one release. The
# backend, data-init and UI images come from ARM_IMAGE_PREFIX/ARM_IMAGE_TAG
# through docker-compose.release.yml; the ripper and transcode images are
# variables the compose template already reads. Those four move with the
# release only while they still hold the value armctl last wrote; one the user
# changed is kept, and reported, so it is never silently replaced.
write_image_pins() {
    local tag="$1" file="${2:-${ENV_FILE}}" prefix old_prefix old_tag
    [[ -n "${tag}" ]] || err "no release version to pin the images to"
    old_prefix="$(sed -nE 's/^ARM_IMAGE_PREFIX=(.+)$/\1/p' "${file}" 2>/dev/null | tail -n1)"
    old_tag="$(sed -nE 's/^ARM_IMAGE_TAG=(.+)$/\1/p' "${file}" 2>/dev/null | tail -n1)"
    prefix="${IMAGE_PREFIX_ARG:-${old_prefix}}"
    prefix="${prefix:-${ARM_IMAGE_PREFIX_DEFAULT}}"
    env_set ARM_IMAGE_PREFIX "${prefix}" "${file}"
    env_set ARM_IMAGE_TAG "${tag}" "${file}"
    pin_image ARM_RIPPER_IMAGE arm-ripper ""
    pin_image ARM_TRANSCODE_IMAGE arm-transcode ""
    pin_image ARM_TRANSCODE_IMAGE_QSV arm-transcode -intel
    pin_image ARM_TRANSCODE_IMAGE_VAAPI arm-transcode -amd
}

# pin_image <key> <image> <tag suffix>: write_image_pins' per-image step; reads
# its file, prefix, tag, old_prefix and old_tag.
pin_image() {
    local key="$1" image="$2" suffix="$3" current
    current="$(sed -nE "s/^${key}=(.*)\$/\\1/p" "${file}" 2>/dev/null | tail -n1)"
    if [[ -n "${current}" && "${current}" != "${old_prefix}/${image}:${old_tag}${suffix}" ]]; then
        log "keeping your ${key}=${current} (it does not follow the release; update it yourself)"
        return 0
    fi
    env_set "${key}" "${prefix}/${image}:${tag}${suffix}" "${file}"
}

# Write ENV_FILE from the bundle's .env.example. Secrets are generated once
# and kept on every later run; everything detected or answered is rewritten.
write_env() {
    local example="${ARMCTL_RELEASE_DIR}/.env.example" key fresh=1
    if [[ -f "${ENV_FILE}" ]]; then
        fresh=0
        log ".env exists; keeping its secrets and refreshing detected values"
        env_merge_new_keys "${example}" "${ENV_FILE}"
    else
        log "generating .env with random secrets"
        mkdir -p "$(dirname "${ENV_FILE}")"
        sed \
            -e "s|change-me-openssl-rand-hex-24|$(openssl rand -hex 24)|" \
            -e "s|change-me-openssl-rand-hex-32|$(openssl rand -hex 32)|" \
            "${example}" > "${ENV_FILE}"
        chmod 600 "${ENV_FILE}"
    fi

    # The file owner is the installing user on a fresh install. After that it is
    # the user's to change (to match a media server), so a re-run keeps it.
    if [[ "${fresh}" -eq 1 || -z "$(env_file_value PUID)" ]]; then
        env_set PUID "$(id -u)"
    fi
    if [[ "${fresh}" -eq 1 || -z "$(env_file_value PGID)" ]]; then
        env_set PGID "$(id -g)"
    fi
    env_set CDROM_GID "$(detect_cdrom_gid)"
    env_set ARMCTL_PROFILE "${PROFILE}"
    # The template defaults these from ${PWD}, the folder compose was started
    # in. armctl can be run from anywhere, so they are always written in full.
    env_set ARM_HOST_RAW_PATH "${RAW_PATH}"
    env_set ARM_HOST_MEDIA_PATH "${MEDIA_PATH}"
    if [[ -n "${STAGING_PATH}" ]]; then
        env_set ARM_HOST_STAGING_PATH "${STAGING_PATH}"
    else
        env_unset ARM_HOST_STAGING_PATH
    fi
    env_set ARM_HOST_ISO_LIBRARY_PATH "${ISO_PATH}"
    env_set ARM_HOST_LOGS_PATH "${ARM_DIR}/logs"
    if [[ -z "$(env_file_value ARM_ALLOWED_ORIGINS)" ]]; then
        env_set ARM_ALLOWED_ORIGINS "https://localhost:8081"
    fi
    write_image_pins "${ARM_IMAGE_TAG_DEFAULT}"

    if [[ "${PROFILE}" == ripper-only ]]; then
        env_set ARM_TRANSCODE_CAPABLE false
    else
        env_set ARM_TRANSCODE_CAPABLE true
    fi

    if [[ "${PROFILE}" == offload ]]; then
        env_set ARM_TRANSCODE_DOCKER_HOST "${REMOTE_DOCKER_HOST}"
        env_set ARM_TRANSCODE_BACKEND_URL "${REMOTE_BACKEND_URL}"
        env_set ARM_TRANSCODE_PUID "${REMOTE_TRANSCODE_PUID}"
        env_set ARM_TRANSCODE_PGID "${REMOTE_TRANSCODE_PGID}"
        env_set ARM_TRANSCODE_SSH_DIR "${ARM_DIR}/ssh"
        env_set ARM_GPUS "${REMOTE_GPUS:-[]}"
        env_set ARM_RENDER_GID "${REMOTE_RENDER_GID:-}"
    else
        for key in ARM_TRANSCODE_DOCKER_HOST ARM_TRANSCODE_BACKEND_URL ARM_TRANSCODE_PUID \
                   ARM_TRANSCODE_PGID ARM_TRANSCODE_SSH_DIR; do
            env_unset "${key}"
        done
        refresh_arm_gpus
        env_set ARM_RENDER_GID "$(detect_render_gid || true)"
    fi
    write_certs_env
}

# The certs folders the containers mount the CA from. Transcoders mount
# ARM_HOST_CERTS_PATH, rippers ARM_RIPPER_CERTS_PATH (else the same folder).
# Both must hold this install's CA. With offload the transcoders run on the
# remote daemon and mount certs from ITS path, so the two differ by design.
# KEEP_CERTS_ENV=1 (see reconcile_certs_env) leaves the user's values alone.
write_certs_env() {
    [[ "${KEEP_CERTS_ENV:-0}" -eq 1 ]] && return 0
    if [[ "${PROFILE}" == offload ]]; then
        env_set ARM_HOST_CERTS_PATH "$(offload_certs_path "${REMOTE_DOCKER_HOST}")"
        env_set ARM_RIPPER_CERTS_PATH "${ARM_DIR}/certs"
    else
        env_set ARM_HOST_CERTS_PATH "${ARM_DIR}/certs"
        env_unset ARM_RIPPER_CERTS_PATH
    fi
}

stdin_is_tty() { [[ -t 0 ]]; }

# certs_env_stale: print each certs setting of an existing .env that names a
# folder other than this install's (one "KEY=value" per line). The remote
# ARM_HOST_CERTS_PATH of the offload profile is not this host's to judge.
certs_env_stale() {
    local want="${ARM_DIR}/certs" host ripper
    host="$(env_file_value ARM_HOST_CERTS_PATH)"
    ripper="$(env_file_value ARM_RIPPER_CERTS_PATH)"
    if [[ "${PROFILE}" != offload && -n "${host}" && "$(realpath -m "${host}")" != "$(realpath -m "${want}")" ]]; then
        printf 'ARM_HOST_CERTS_PATH=%s\n' "${host}"
    fi
    if [[ -n "${ripper}" && "$(realpath -m "${ripper}")" != "$(realpath -m "${want}")" ]]; then
        printf 'ARM_RIPPER_CERTS_PATH=%s\n' "${ripper}"
    fi
}

# On a re-run, an .env that names another folder for the certs (another
# stack's, say) gives the transcoders a CA that did not sign this backend's
# certificate: every transcoder then fails its TLS handshake. Offer to point
# them at this install's folder. Unattended runs fix it, as every run did
# before; a terminal can decline, which keeps the values and leaves the
# check after write_env to warn.
reconcile_certs_env() {
    local stale line
    KEEP_CERTS_ENV=0
    [[ -f "${ENV_FILE}" ]] || return 0
    stale="$(certs_env_stale)"
    [[ -n "${stale}" ]] || return 0
    warnline "the existing .env points at certificates that are not this install's (${ARM_CERTS_DIR}):"
    while IFS= read -r line; do log "  ${line}"; done <<<"${stale}"
    if [[ "${ARMCTL_ASSUME}" != yes ]] && stdin_is_tty \
        && confirm "Keep these values instead of pointing them at ${ARM_CERTS_DIR}?"; then
        KEEP_CERTS_ENV=1
        SKIPPED+=("certificate paths in .env (kept: transcoders may fail TLS verification)")
        return 0
    fi
    log "pointing them at ${ARM_CERTS_DIR}"
}

# certs_dir_problem <dir>: what is wrong with a certs folder, or nothing.
certs_dir_problem() {
    local dir="$1"
    if [[ ! -d "${dir}" ]]; then
        printf 'the certs folder %s does not exist' "${dir}"
    elif [[ ! -f "${dir}/arm-ca.crt" ]]; then
        printf 'the certs folder %s has no arm-ca.crt' "${dir}"
    elif [[ ! -f "${dir}/arm-backend.crt" ]]; then
        printf 'the certs folder %s has no arm-backend.crt' "${dir}"
    elif ! openssl verify -CAfile "${dir}/arm-ca.crt" "${dir}/arm-backend.crt" >/dev/null 2>&1; then
        printf 'the arm-ca.crt in %s did not sign the backend certificate beside it' "${dir}"
    fi
}

# certs_env_problems: print what is wrong with the certs folders the .env now
# names, one line each. The folders rippers and (without offload) transcoders
# mount must hold the CA that signed the backend's certificate, and be the
# same folder.
certs_env_problems() {
    local host ripper dir problem
    host="$(env_file_value ARM_HOST_CERTS_PATH)"
    ripper="$(env_file_value ARM_RIPPER_CERTS_PATH)"
    if [[ "${PROFILE}" == offload ]]; then
        host=""
    elif [[ -n "${ripper}" && "$(realpath -m "${ripper}")" != "$(realpath -m "${host}")" ]]; then
        printf 'ARM_RIPPER_CERTS_PATH (%s) and ARM_HOST_CERTS_PATH (%s) differ; with local transcoding they must be the same folder\n' \
            "${ripper}" "${host}"
    fi
    for dir in "${host}" "${ripper}"; do
        [[ -n "${dir}" ]] || continue
        problem="$(certs_dir_problem "${dir}")"
        [[ -z "${problem}" ]] || printf '%s\n' "${problem}"
    done | sort -u
    [[ "${PROFILE}" == offload && -z "${ripper}" ]] && printf 'ARM_RIPPER_CERTS_PATH is not set\n'
    return 0
}

# Check the written .env: stop on a certs setting that would give transcoders
# or rippers the wrong CA, unless the user chose to keep it (then warn).
verify_certs_env() {
    local problems line
    problems="$(certs_env_problems)"
    if [[ -z "${problems}" ]]; then
        okline "certificate folders in .env hold this install's CA"
        return 0
    fi
    if [[ "${KEEP_CERTS_ENV:-0}" -eq 1 ]]; then
        while IFS= read -r line; do warnline "${line}"; done <<<"${problems}"
        return 0
    fi
    while IFS= read -r line; do failline "${line}"; done <<<"${problems}"
    err "the certificate settings in ${ENV_FILE} are wrong (above); fix them and run the installer again"
}

# The per-install compose overlay: where raw rips, finished media and (when set) staging live,
# and, for offload, the ssh folder and the published callback port. It is
# rewritten in full each time, so a changed answer never leaves a stale entry.
# Compose replaces a template mount that targets the same container path.
write_host_overlay() {
    local tmp="${HOST_OVERLAY}.tmp"
    mkdir -p "$(dirname "${HOST_OVERLAY}")"
    {
        # shellcheck disable=SC2016 # backticks are literal text in the comment
        printf '# Generated by armctl install. Do not edit; run `armctl install` again to change it.\n'
        printf 'services:\n'
        printf '  arm-backend:\n'
        printf '    volumes:\n'
        printf '      - "%s:/raw"\n' "${RAW_PATH}"
        printf '      - "%s:/media"\n' "${MEDIA_PATH}"
        if [[ -n "${STAGING_PATH}" ]]; then
            printf '      - "%s:/staging"\n' "${STAGING_PATH}"
        fi
        if [[ "${PROFILE}" == offload ]]; then
            printf '      - "%s:/home/arm/.ssh:ro"\n' "${ARM_DIR}/ssh"
            printf '    ports:\n'
            printf '      - "%s:8443"\n' "$(offload_backend_port "${REMOTE_BACKEND_URL}")"
        fi
    } > "${tmp}"
    mv "${tmp}" "${HOST_OVERLAY}"
}
