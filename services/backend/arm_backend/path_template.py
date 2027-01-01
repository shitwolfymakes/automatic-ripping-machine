"""Path-template token expansion + save-time validation.

Templates reference `{token}` (required) or `{token?}` (optional: dropped, with
a wrapping ()/[] pair and one leading space, when its value is empty).

The token whitelist per `MediaType` mirrors the token table in `docs/developers/architecture/02-job-lifecycle.md`.
Save-time validation expands the template against a synthetic context that
populates every legal token; an empty expansion or an unknown token both
raise `TemplateValidationError`.

Every expansion is a path relative to MEDIA_ROOT: a template starting with `/`,
or an expansion that is absolute, holds a `..` segment or a NUL byte, raises,
so neither a template nor a metadata value can point an output outside it.
"""

import re

from arm_common.enums import EXTRA_ROLES, MediaType, TrackRole
from arm_common.schemas.naming import TemplateScope

_TOKEN_RE = re.compile(r"\{(\w+)(\?)?\}")
# An optional token, optionally wrapped by one ()/[] pair that contains only it,
# optionally preceded by one space. Groups 1-3 hold the name for each shape.
_OPTIONAL_RE = re.compile(r" ?(?:\(\{(\w+)\?\}\)|\[\{(\w+)\?\}\]|\{(\w+)\?\})")


class TemplateValidationError(ValueError):
    pass


# The token only an extras template may use: the extra's own title (TheDiscDB's or the operator's), else `Track NN`.
EXTRA_TITLE_TOKEN = "extra_title"

# The folder each extra kind goes in, under the movie's folder (Plex's names; it has no `Extras` folder).
_EXTRA_FOLDERS: dict[TrackRole, str] = {
    TrackRole.TRAILER: "Trailers",
    TrackRole.FEATURETTE: "Featurettes",
    TrackRole.DELETED_SCENE: "Deleted Scenes",
    TrackRole.BEHIND_THE_SCENES: "Behind The Scenes",
    TrackRole.INTERVIEW: "Interviews",
    TrackRole.SHORT: "Shorts",
    TrackRole.EXTRA: "Other",
}

# Plex's inline-extra suffix per kind: the file name must end with it (`Name-trailer.mkv`).
_EXTRA_SUFFIXES: dict[TrackRole, str] = {
    TrackRole.TRAILER: "-trailer",
    TrackRole.FEATURETTE: "-featurette",
    TrackRole.DELETED_SCENE: "-deleted",
    TrackRole.BEHIND_THE_SCENES: "-behindthescenes",
    TrackRole.INTERVIEW: "-interview",
    TrackRole.SHORT: "-short",
    TrackRole.EXTRA: "-other",
}

# The folder every extra of a title goes under: the movie's folder, or the show's (Plex and Jellyfin read a show's
# extras from folders in the show folder, so a disc's extras need no season).
_EXTRAS_PARENT: dict[MediaType, str] = {
    MediaType.MOVIE: "{title} ({year?})",
    MediaType.TV: "{show} ({year?})",
}
# The media types whose sessions carry extras templates.
EXTRAS_MEDIA_TYPES: tuple[MediaType, ...] = tuple(_EXTRAS_PARENT)
# How a preset ends for a session with no transcode preset, which has no `{transcode_slug}` or `{ext}`: the ripped
# title is moved as it is, and MakeMKV writes every title as `.mkv`.
_RIP_ONLY_EXT = ".mkv"


def _folders_presets(media_type: MediaType, *, with_preset: bool) -> dict[str, str]:
    tail = " - {transcode_slug}.{ext}" if with_preset else _RIP_ONLY_EXT
    parent = _EXTRAS_PARENT[media_type]
    return {role.value: f"{parent}/{_EXTRA_FOLDERS[role]}/{{extra_title}}{tail}" for role in EXTRA_ROLES}


def _suffix_presets(media_type: MediaType, *, with_preset: bool) -> dict[str, str]:
    head, tail = (" - {transcode_slug}", ".{ext}") if with_preset else ("", _RIP_ONLY_EXT)
    parent = _EXTRAS_PARENT[media_type]
    return {role.value: f"{parent}/{{extra_title}}{head}{_EXTRA_SUFFIXES[role]}{tail}" for role in EXTRA_ROLES}


# The "Folder" preset: every extra kind in its own folder beside the film. New movie sessions start from it.
DEFAULT_EXTRAS_TEMPLATES: dict[str, str] = _folders_presets(MediaType.MOVIE, with_preset=True)

# The same folders for a session with no transcode preset, which has no `{transcode_slug}` or `{ext}`.
DEFAULT_EXTRAS_TEMPLATES_NO_PRESET: dict[str, str] = _folders_presets(MediaType.MOVIE, with_preset=False)

# The "Suffix" preset: Plex's inline extras, beside the film with the kind as the file name's ending.
SUFFIX_EXTRAS_TEMPLATES: dict[str, str] = _suffix_presets(MediaType.MOVIE, with_preset=True)
SUFFIX_EXTRAS_TEMPLATES_NO_PRESET: dict[str, str] = _suffix_presets(MediaType.MOVIE, with_preset=False)

# The same presets for a TV session, under the show's folder.
DEFAULT_TV_EXTRAS_TEMPLATES: dict[str, str] = _folders_presets(MediaType.TV, with_preset=True)


def default_extras_templates(media_type: MediaType, has_transcode_preset: bool) -> dict[str, str]:
    """A fresh copy of the folder defaults for a session of `media_type`, with or without a transcode preset."""
    return _folders_presets(media_type, with_preset=has_transcode_preset)


def suffix_extras_templates(media_type: MediaType, has_transcode_preset: bool) -> dict[str, str]:
    """A fresh copy of the suffix preset for a session of `media_type`, with or without a transcode preset."""
    return _suffix_presets(media_type, with_preset=has_transcode_preset)


def switch_extras_presets(
    templates: dict[str, str], media_type: MediaType, *, had_transcode_preset: bool, has_transcode_preset: bool
) -> dict[str, str]:
    """Move each template that is still a preset of the old variant (with or without a transcode preset) to the
    same preset of the new one; a customised template is kept as it is."""
    if had_transcode_preset == has_transcode_preset:
        return dict(templates)
    old_folders, new_folders = (
        default_extras_templates(media_type, v) for v in (had_transcode_preset, has_transcode_preset)
    )
    old_suffix, new_suffix = (
        suffix_extras_templates(media_type, v) for v in (had_transcode_preset, has_transcode_preset)
    )
    out: dict[str, str] = {}
    for role, template in templates.items():
        if template == old_folders.get(role):
            out[role] = new_folders[role]
        elif template == old_suffix.get(role):
            out[role] = new_suffix[role]
        else:
            out[role] = template
    return out


# Per-media-type allowed tokens.
_ALLOWED_TOKENS_BY_MEDIA: dict[MediaType, set[str]] = {
    MediaType.MOVIE: {
        "title",
        "year",
        "edition",
        "plex_edition",
        "track",
        "track_label",
        "duration_human",
        "transcode_slug",
        "ext",
    },
    MediaType.TV: {
        "show",
        "year",
        "season",
        "disc",
        "track",
        "episode",
        "episode_title",
        "duration_human",
        "transcode_slug",
        "ext",
    },
    MediaType.MUSIC: {"artist", "album", "disc", "track", "track_title", "transcode_slug", "ext"},
    MediaType.DATA: {"title"},
    MediaType.ISO: {"title", "year", "ext"},
}

# Synthetic stand-ins used at save-time validation. Every legal token gets a
# non-empty value so the validator can spot empty expansions and missing tokens.
_SYNTHETIC_CONTEXTS: dict[MediaType, dict[str, str]] = {
    MediaType.MOVIE: {
        "title": "Iron Man",
        "year": "2008",
        "edition": "Director's Cut",
        "plex_edition": "{edition-Director's Cut}",
        "track": "01",
        "track_label": "Track 01",
        "duration_human": "02h05m",
        "transcode_slug": "plex-1080p-h265",
        "ext": "mkv",
    },
    MediaType.TV: {
        "show": "Battlestar Galactica",
        "year": "2004",
        "season": "01",
        "disc": "01",
        "track": "01",
        "episode": "01",
        "episode_title": "Pilot",
        "duration_human": "00h45m",
        "transcode_slug": "plex-1080p-h265",
        "ext": "mkv",
    },
    MediaType.MUSIC: {
        "artist": "Pink Floyd",
        "album": "The Dark Side of the Moon",
        "disc": "01",
        "track": "01",
        "track_title": "Speak to Me",
        "transcode_slug": "flac",
        "ext": "flac",
    },
    MediaType.DATA: {"title": "Data Disc"},
    MediaType.ISO: {"title": "Iron Man", "year": "2008", "ext": "iso"},
}


def _allowed_tokens(media_type: MediaType, scope: TemplateScope) -> set[str]:
    """The tokens a template of `scope` may use; only a movie or TV session has extras templates."""
    allowed = _ALLOWED_TOKENS_BY_MEDIA[media_type]
    if scope == "main":
        return allowed
    if media_type not in EXTRAS_MEDIA_TYPES:
        raise TemplateValidationError(f"extras templates are not supported for media_type={media_type.value}")
    return allowed | {EXTRA_TITLE_TOKEN}


def synthetic_context(media_type: MediaType, scope: TemplateScope = "main") -> dict[str, str]:
    """Return a copy of the synthetic stand-in values for a media type.

    Public accessor over the save-time-validation context. Callers (e.g. the
    naming-preview router) may merge real values on top; returning a copy keeps
    the module-level table immutable. An extras template also gets `{extra_title}`.
    """
    ctx = dict(_SYNTHETIC_CONTEXTS[media_type])
    if scope == "extra":
        _allowed_tokens(media_type, scope)
        ctx[EXTRA_TITLE_TOKEN] = "Theatrical Trailer"
    return ctx


class _StrictDict(dict[str, str]):
    """`format_map` helper that raises `TemplateValidationError` on unknown tokens."""

    def __missing__(self, key: str) -> str:
        raise TemplateValidationError(f"unknown token: {{{key}}}")


def expand_template(template: str, ctx: dict[str, str], *, allow_empty: bool = False) -> str:
    """Expand `{token}` / `{token?}` references against `ctx`. Unknown tokens raise.

    An optional token whose value is empty is removed together with a ()/[]
    pair wrapping only it and one preceding space; segments are then trimmed of
    edge whitespace and empty ones (with leading/trailing `/`) collapse. That
    collapse only happens when an optional token was dropped; otherwise the
    output is left byte-identical. A result that is empty after that raises,
    unless `allow_empty` (a caller expanding one segment at a time). A result
    that could leave MEDIA_ROOT raises too (`check_inside_media_root`).
    """
    if template.startswith("/"):
        raise TemplateValidationError(_OUTSIDE_ROOT + ": remove the leading '/'")
    dropped = False

    def _optional(m: re.Match[str]) -> str:
        nonlocal dropped
        name = m.group(1) or m.group(2) or m.group(3)
        if name in ctx and not ctx[name]:
            dropped = True
            return ""
        # Present (or unknown, so format_map raises "unknown token"): strip the "?".
        return m.group(0).replace("?}", "}")

    try:
        out = _OPTIONAL_RE.sub(_optional, template).format_map(_StrictDict(ctx))
    except TemplateValidationError:
        raise
    except (IndexError, ValueError) as exc:
        raise TemplateValidationError(f"malformed template: {exc}") from exc
    if dropped:
        out = "/".join(seg for seg in (s.strip() for s in out.split("/")) if seg)
        if not out and not allow_empty:
            raise TemplateValidationError("output path is empty once optional tokens with no value are dropped")
    check_inside_media_root(out)
    return out


_OUTSIDE_ROOT = "output path must stay inside the media root"


def check_inside_media_root(path: str) -> None:
    """Raise unless `path` is relative with no `..` segment and no NUL byte."""
    if "\x00" in path:
        raise TemplateValidationError(_OUTSIDE_ROOT + ": it contains a NUL byte")
    if path.startswith("/"):
        raise TemplateValidationError(_OUTSIDE_ROOT + f": {path!r} is absolute")
    if ".." in path.split("/"):
        raise TemplateValidationError(_OUTSIDE_ROOT + f": {path!r} has a '..' segment")


def referenced_tokens(template: str) -> set[str]:
    return {m.group(1) for m in _TOKEN_RE.finditer(template)}


def optional_tokens(template: str) -> set[str]:
    return {m.group(1) for m in _TOKEN_RE.finditer(template) if m.group(2)}


def required_tokens(template: str) -> set[str]:
    """Tokens used at least once without `?` (a token used both ways stays required)."""
    return {m.group(1) for m in _TOKEN_RE.finditer(template) if not m.group(2)}


# Tokens that always have a value when allowed, so `?` on them is meaningless.
NEVER_OPTIONAL = frozenset({"ext", "transcode_slug", EXTRA_TITLE_TOKEN})


def expand_without_optional(template: str, media_type: MediaType, scope: TemplateScope = "main") -> str | None:
    """Synthetic expansion with every optional token empty; None if the template has none."""
    opt = optional_tokens(template)
    if not opt:
        return None
    ctx = synthetic_context(media_type, scope)
    for tok in opt:
        ctx[tok] = ""
    return expand_template(template, ctx)


def validate_template(
    template: str, media_type: MediaType, has_transcode_preset: bool, scope: TemplateScope = "main"
) -> str:
    """Reject templates with disallowed/empty tokens. Returns the synthetic expansion as a preview hint.

    `scope` "extra" validates one entry of a session's extras templates: the movie tokens plus `{extra_title}`,
    which the main template may not use."""
    if not template.strip():
        raise TemplateValidationError("the template is empty")
    tokens = referenced_tokens(template)
    allowed = _allowed_tokens(media_type, scope)

    illegal = tokens - allowed
    if illegal:
        raise TemplateValidationError(f"tokens not allowed for media_type={media_type.value}: {sorted(illegal)}")

    never = optional_tokens(template) & NEVER_OPTIONAL
    if never:
        tok = min(never)
        raise TemplateValidationError(f"{{{tok}?}} can't be optional: {{{tok}}} always has a value when it is allowed")

    if "transcode_slug" in tokens and not has_transcode_preset:
        raise TemplateValidationError("{transcode_slug} requires a transcode preset; this session has none")
    if "ext" in tokens and not has_transcode_preset and media_type != MediaType.ISO:
        raise TemplateValidationError("{ext} requires a transcode preset (or media_type=iso, which is fixed)")

    # The synthetic context has a value for every token, so this fails only for a path that leaves the media root.
    expansion = expand_template(template, synthetic_context(media_type, scope))
    # Raises if nothing is left once every optional token is empty.
    expand_without_optional(template, media_type, scope)
    return expansion


def validate_extras_templates(
    templates: dict[str, str] | None, media_type: MediaType, has_transcode_preset: bool
) -> None:
    """Check a session's extras templates: a movie or TV session carries one valid template per extra role, any
    other media type carries none."""
    if media_type not in EXTRAS_MEDIA_TYPES:
        if templates is not None:
            raise TemplateValidationError(f"extras_templates is only for movie and tv sessions, not {media_type.value}")
        return
    if templates is None:
        raise TemplateValidationError(f"extras_templates is required for a {media_type.value} session")
    expected = {role.value for role in EXTRA_ROLES}
    if set(templates) != expected:
        raise TemplateValidationError(f"extras_templates needs exactly these roles: {sorted(expected)}")
    for role in sorted(expected):
        try:
            validate_template(templates[role], media_type, has_transcode_preset, "extra")
        except TemplateValidationError as exc:
            raise TemplateValidationError(f"extras_templates[{role}]: {exc}") from exc


# Human-readable description per token, surfaced by GET /api/naming/variables.
_TOKEN_DESCRIPTIONS: dict[str, str] = {
    "title": "Movie/feature title",
    "extra_title": (
        "The extra's own title (from TheDiscDB, or typed on the track), or Track NN when it has none. "
        "Extras templates only"
    ),
    "show": "TV show name",
    "year": "Release year. Write {year?} to drop it, with its brackets, when the year is unknown",
    "season": "Season number, zero-padded",
    "episode": "Episode number, zero-padded (01, or 01-E02 for a two-episode title)",
    "episode_title": "Episode title",
    "disc": "Disc number within the set",
    "track": "Track number, zero-padded (video tracks count from 1)",
    "track_label": "Track NN for a track with no title of its own, empty otherwise. Write ({track_label?}) to drop it",
    "edition": (
        "Name of this version of the film: the track's edition (Director's Cut), or, when the job keeps more than one "
        "version, a name that tells them apart (3D, Angle 2, Theatrical 3D). Write [{edition?}] to drop it, with its "
        "brackets, when there is none"
    ),
    "plex_edition": (
        "The same name in Plex's edition form, {edition-Director's Cut}. Write {plex_edition?} to drop it when there is none"
    ),
    "track_title": "Per-track title (music)",
    "artist": "Album artist (music)",
    "album": "Album name (music)",
    "duration_human": "Human-readable runtime, e.g. 02h05m",
    "transcode_slug": "Slug of the applied transcode preset",
    "ext": "Output file extension",
}


def tokens_for_media(media_type: MediaType, scope: TemplateScope = "main") -> list[dict[str, str]]:
    """Return the allowed tokens for a media type and template scope with descriptions, sorted."""
    return [
        {"token": tok, "description": _TOKEN_DESCRIPTIONS.get(tok, "")}
        for tok in sorted(_allowed_tokens(media_type, scope))
    ]
