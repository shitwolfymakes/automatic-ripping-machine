"""Result type and JSON helper every metadata provider client shares."""

from dataclasses import dataclass, field, replace
from typing import Annotated, Any, Literal, Union

from arm_backend.external_http import LookupError
from arm_common.countries import to_alpha2
from arm_common.schemas import ExternalIds
from arm_common.schemas.external_ids import CROSS_REFERENCE_ID
from arm_common.schemas.music_extension import MusicExtension
from arm_common.schemas.video_extension import VideoExtension
from pydantic import Field


@dataclass(slots=True)
class ProviderRef:
    """Where a record came from: the provider's id (stamped by the caller that knows which client produced the hit,
    None for a record built outside them), the provider's own id for the hit, and the payload it was parsed from.
    The client that built the record may add to `raw` as it fetches more of the same payload."""

    provider: str | None = None
    ref: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


# The media-specific part of a provider record: one member per kind of media, told apart by `kind`. Films and shows
# share the "video" member; music has its own. To add a kind, write its member model (with its own `kind` literal) in
# its own module and add it to this union; code that reads the kind's facts goes through that member's accessor.
RecordExtension = Annotated[Union[VideoExtension, MusicExtension], Field(discriminator="kind")]

# The extension family each record kind takes.
_EXTENSION_FAMILY: dict[str, str] = {"movie": "video", "tv": "video", "music": "music"}


@dataclass(slots=True)
class ProviderRecord:
    """One provider hit, in the shape every provider shares. What only one kind of media has lives in `extension`;
    what only one provider has stays in `ref.raw`."""

    title: str
    year: int | None
    kind: Literal["movie", "tv", "music"]
    ref: ProviderRef = field(default_factory=ProviderRef)
    ids: ExternalIds = field(default_factory=dict)
    # Each client computes its own renderable poster URL; None when it has none.
    poster_url: str | None = None
    # The plot summary as plain text; None when the provider states none.
    overview: str | None = None
    # Every other title the provider knows for the work, excluding `title` (TMDb lists the title in its original
    # language first).
    titles: tuple[str, ...] = ()
    extension: RecordExtension | None = None

    def __post_init__(self) -> None:
        if self.extension is not None and self.extension.kind != _EXTENSION_FAMILY[self.kind]:
            raise ValueError(f"a {self.kind} record cannot carry a {self.extension.kind} extension")

    @property
    def lookup_id(self) -> str | None:
        """The id a candidate is looked up by: the cross-reference id first, else the provider's own."""
        return self.ids.get(CROSS_REFERENCE_ID) or self.ref.ref


def stamp_provider(result: ProviderRecord, provider: str) -> ProviderRecord:
    """A copy of `result` recording `provider` as its source; `result` itself is left as it was."""
    return replace(result, ref=replace(result.ref, provider=provider))


def video_extension(result: ProviderRecord) -> VideoExtension | None:
    """The film or show part of `result`; None for a record of any other kind of media, or one that states none."""
    extension = result.extension
    return extension if isinstance(extension, VideoExtension) else None


def music_extension(result: ProviderRecord) -> MusicExtension | None:
    """The music part of `result`; None for a record of any other kind of media."""
    extension = result.extension
    return extension if isinstance(extension, MusicExtension) else None


def http_url(value: Any) -> str | None:
    """`value` when it is a string starting with http (an image URL a provider sent); None otherwise ("N/A", a
    missing or non-string value)."""
    return value if isinstance(value, str) and value.startswith("http") else None


def first_str(*candidates: Any) -> str | None:
    for c in candidates:
        if isinstance(c, str) and c and c != "N/A":
            return c
        if isinstance(c, int):
            return str(c)
    return None


def other_titles(title: str | None, *candidates: Any) -> tuple[str, ...]:
    """The non-empty string `candidates`, without `title` and without repeats (case-insensitive), in order."""
    seen = {title.casefold()} if title else set()
    out: list[str] = []
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip() and candidate.casefold() not in seen:
            seen.add(candidate.casefold())
            out.append(candidate)
    return tuple(out)


def country_codes(*candidates: Any) -> tuple[str, ...]:
    """The alpha-2 codes of the country codes among `candidates` (alpha-2 or alpha-3, any case), without repeats;
    anything else is dropped."""
    codes = (to_alpha2(c) if isinstance(c, str) else None for c in candidates)
    return tuple(dict.fromkeys(c for c in codes if c is not None))


def object_body(body: Any, provider: str) -> dict[str, Any]:
    """A parsed JSON body as an object. A broken mirror can answer with a bare
    list; that raises `LookupError` (one provider's miss) instead of an
    AttributeError that would escape the provider guard and fail identify."""
    if not isinstance(body, dict):
        raise LookupError(f"{provider} returned a non-object JSON response")
    return body
