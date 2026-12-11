"""The video member of a provider record's extension (`VideoExtension`) and of its search-result view
(`VideoRecordExtension`). Films and shows share it: the record's own `kind` says which one it is."""

from typing import Literal

from pydantic import BaseModel, Field

from arm_common.schemas.job_metadata import IdentityFacts


class VideoExtension(BaseModel):
    """What a film or a show adds to a provider record: the facts the match picker shows, the length the provider
    states and the countries of origin."""

    kind: Literal["video"]
    # Computed by the client that parsed the payload. The overview is the record's own, never in here.
    facts: IdentityFacts | None = None
    # The length the provider states, in minutes: a film's run, or a show's episode length. None when it states none.
    runtime_minutes: float | None = None
    # Countries of origin as upper-case ISO 3166-1 alpha-2 codes.
    origin_countries: tuple[str, ...] = Field(default_factory=tuple)


class VideoRecordExtension(BaseModel):
    """What a film or show search result shows of its extension: the facts only."""

    kind: Literal["video"]
    facts: IdentityFacts | None = None
