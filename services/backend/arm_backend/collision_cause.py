"""Why tracks of one session apply share an output path: the cause `explain_duplicates` puts on each such
collision (a shared filename override, the same episode placement, an override on some tracks that writes the
name the template gives the rest, or a template that names them alike), for the apply dialog and the parked notes
to say and offer a fix for."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from pathlib import PurePosixPath

from arm_backend.identify.resolve.precedence import MANUAL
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


def _without_overrides(naming: OutputNaming, track_ids: Collection[str]) -> dict[str, str]:
    """Every track's output path, by track id, once the filename overrides of `track_ids` are cleared. The
    template already rendered for those tracks before their overrides were applied, so this resolves."""
    resolved = outputs_with(naming, lambda t: {"custom_filename": None} if t.id in track_ids else {})
    return {r.track_id: r.output_path for r in resolved}


def _freed_by_clearing(naming: OutputNaming, groups: list[list[Track]]) -> dict[str, str]:
    """The path the first track of each group resolves to once the filename overrides of all `groups` are cleared
    in one go, by that track's id, for the groups the clearing frees. A group whose cleared names still collide
    (with each other, with another group's, or with a track outside) keeps its overrides, since clearing them
    would change nothing but lose them; the rest are then cleared without it."""
    clearing = groups
    while clearing:
        paths = _without_overrides(naming, {t.id for group in clearing for t in group})
        taken = Counter(paths.values())
        freed = [group for group in clearing if all(taken[paths[t.id]] == 1 for t in group)]
        if len(freed) == len(clearing):
            return {group[0].id: paths[group[0].id] for group in clearing}
        clearing = freed
    return {}


def _cleared_examples(naming: OutputNaming, groups: list[list[Track]]) -> dict[str, str]:
    """The cleared example of each group that shares a filename override, by its first track's id (see
    `_freed_by_clearing`). The overrides set by hand are cleared together, as the apply dialog's Clear overrides
    does; any other group's are cleared alone."""
    shared = [group for group in groups if group and _shared_custom_filename(group) is not None]
    by_hand = [group for group in shared if _provenance(group[0], "custom_filename") == MANUAL]
    cleared = _freed_by_clearing(naming, by_hand)
    for group in shared:
        if group not in by_hand:
            cleared |= _freed_by_clearing(naming, [group])
    return cleared


def _named_by_override_alone(naming: OutputNaming, group: list[Track], path: str) -> list[Track]:
    """The tracks of `group` that only a filename override puts on `path`'s file name: the template names them
    something else. Empty when no track carries an override, or the template gives every one that name anyway."""
    overridden = {t.id for t in group if t.custom_filename}
    if not overridden:
        return []
    name = PurePosixPath(path).name
    cleared = _without_overrides(naming, overridden)
    return [t for t in group if t.id in overridden and PurePosixPath(cleared[t.id]).name != name]


def _has_track_token(naming: OutputNaming, track: Track) -> bool:
    """Whether the template `track` is named with has `{track}`, the token that tells a disc's tracks apart."""
    media_type = naming.job.media_type or naming.session.media_type
    category = output_category(track, media_type, disc=disc_titles(naming.tracks))
    try:
        template = _template_for(naming.session, track, category)
    except TemplateValidationError:
        return False
    return "track" in referenced_tokens(template)


def _duplicate_cause(
    collision: CollisionInfo, naming: OutputNaming, group: list[Track], cleared: dict[str, str]
) -> CollisionCause | None:
    """Why `group`, the tracks of `collision`, share its path; `cleared` is `_cleared_examples` of every group."""
    if not group:
        return None
    has_token = _has_track_token(naming, group[0])
    if (name := _shared_custom_filename(group)) is not None:
        return CollisionCause(
            field="custom_filename",
            source=_provenance(group[0], "custom_filename"),
            value=name,
            template_has_track_token=has_token,
            cleared_example=cleared.get(group[0].id),
        )
    if (code := _shared_placement(naming.job, group)) is not None:
        return CollisionCause(
            field="placement",
            source=_provenance(group[0], "episode_number"),
            value=code,
            template_has_track_token=has_token,
        )
    name = PurePosixPath(collision.output_path).name
    if overridden := _named_by_override_alone(naming, group, collision.output_path):
        return CollisionCause(
            field="override_and_template",
            source=_provenance(overridden[0], "custom_filename"),
            value=name,
            template_has_track_token=has_token,
        )
    return CollisionCause(field="template", value=name, template_has_track_token=has_token)


def shared_path(collision: CollisionInfo) -> bool:
    """Two or more tracks of the apply resolve to the path, whatever else holds it (a file on disk, a live task):
    overwrite cannot settle it, since the tracks would still be written to one file."""
    return len(collision.track_ids) > 1


def explain_duplicates(collisions: list[CollisionInfo], naming: OutputNaming) -> list[CollisionInfo]:
    """`collisions` with the cause filled in on each path two tracks of the apply share (`shared_path`)."""
    by_id = {t.id: t for t in naming.tracks}
    groups = {
        c.output_path: [by_id[track_id] for track_id in c.track_ids if track_id in by_id]
        for c in collisions
        if shared_path(c)
    }
    cleared = _cleared_examples(naming, list(groups.values()))
    return [
        c.model_copy(update={"cause": _duplicate_cause(c, naming, groups[c.output_path], cleared)})
        if shared_path(c)
        else c
        for c in collisions
    ]
