"""Why tracks of one session apply share an output path: the cause `explain_duplicates` puts on each such
collision (a shared filename override, the same episode placement, or a template that names them alike), for the
apply dialog and the parked notes to say and offer a fix for."""

from __future__ import annotations

from pathlib import PurePosixPath

from arm_backend.path_template import TemplateValidationError, referenced_tokens
from arm_backend.output_category import disc_titles, output_category
from arm_backend.transcode_apply import (
    OutputNaming,
    _apply_custom_filename,
    _effective_identity,
    _episode_label,
    _template_for,
    outputs_with,
)
from arm_common import Job, Track
from arm_common.schemas import CollisionCause, CollisionInfo


def _shared_custom_filename(group: list[Track]) -> str | None:
    """The filename override every track of `group` carries (compared as the stem it writes), or None."""
    if not all(t.custom_filename for t in group):
        return None
    stems = {_apply_custom_filename("x", t.custom_filename or "") for t in group}
    return group[0].custom_filename if len(stems) == 1 else None


def _episode_code(job: Job, track: Track) -> str | None:
    """`S04E01` (`S04E01-E02` for a range, `E01` with no season) for a placed track, None for an unplaced one."""
    if track.episode_number is None:
        return None
    _, _, season = _effective_identity(job, track)
    prefix = f"S{season:02d}" if season is not None else ""
    return f"{prefix}E{_episode_label(track)}"


def _shared_placement(job: Job, group: list[Track]) -> str | None:
    """The episode code every track of `group` is placed on, or None."""
    codes = {_episode_code(job, t) for t in group}
    return codes.pop() if len(codes) == 1 and None not in codes else None


def _provenance(track: Track, attr: str) -> str | None:
    return (track.identity_provenance or {}).get(attr)


def _cleared_example(naming: OutputNaming, group: list[Track]) -> str | None:
    """The path the first track of `group` resolves to once the group's filename overrides are cleared, when that
    frees the path: None when the cleared names still collide, with each other or with another track's, since
    clearing the overrides would then change nothing but lose them."""
    group_ids = {t.id for t in group}
    # The template already rendered for these tracks before their overrides were applied, so this resolves.
    resolved = outputs_with(naming, lambda t: {"custom_filename": None} if t.id in group_ids else {})
    cleared = [r.output_path for r in resolved if r.track_id in group_ids]
    others = {r.output_path for r in resolved if r.track_id not in group_ids}
    if len(set(cleared)) < len(group) or others & set(cleared):
        return None
    return next((r.output_path for r in resolved if r.track_id == group[0].id), None)


def _has_track_token(naming: OutputNaming, track: Track) -> bool:
    """Whether the template `track` is named with has `{track}`, the token that tells a disc's tracks apart."""
    media_type = naming.job.media_type or naming.session.media_type
    category = output_category(track, media_type, disc=disc_titles(naming.tracks))
    try:
        template = _template_for(naming.session, track, category)
    except TemplateValidationError:
        return False
    return "track" in referenced_tokens(template)


def _duplicate_cause(collision: CollisionInfo, naming: OutputNaming, by_id: dict[str, Track]) -> CollisionCause | None:
    group = [by_id[track_id] for track_id in collision.track_ids if track_id in by_id]
    if not group:
        return None
    has_token = _has_track_token(naming, group[0])
    if (name := _shared_custom_filename(group)) is not None:
        return CollisionCause(
            field="custom_filename",
            source=_provenance(group[0], "custom_filename"),
            value=name,
            template_has_track_token=has_token,
            cleared_example=_cleared_example(naming, group),
        )
    if (code := _shared_placement(naming.job, group)) is not None:
        return CollisionCause(
            field="placement",
            source=_provenance(group[0], "episode_number"),
            value=code,
            template_has_track_token=has_token,
        )
    return CollisionCause(
        field="template", value=PurePosixPath(collision.output_path).name, template_has_track_token=has_token
    )


def shared_path(collision: CollisionInfo) -> bool:
    """Two or more tracks of the apply resolve to the path, whatever else holds it (a file on disk, a live task):
    overwrite cannot settle it, since the tracks would still be written to one file."""
    return len(collision.track_ids) > 1


def explain_duplicates(collisions: list[CollisionInfo], naming: OutputNaming) -> list[CollisionInfo]:
    """`collisions` with the cause filled in on each path two tracks of the apply share (`shared_path`)."""
    by_id = {t.id: t for t in naming.tracks}
    return [
        c.model_copy(update={"cause": _duplicate_cause(c, naming, by_id)}) if shared_path(c) else c for c in collisions
    ]
