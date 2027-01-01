from typing import Literal

from pydantic import BaseModel, Field

from arm_common.enums import MediaType

# Which template a token set or a validation is for: the main-feature (and episode) template, or one entry of a
# session's extras templates, which also has `{extra_title}`.
TemplateScope = Literal["main", "extra"]


class NamingVariable(BaseModel):
    token: str
    description: str


class NamingVariablesResponse(BaseModel):
    # keyed by media_type value, e.g. {"movie": [...], "tv": [...]}
    variables: dict[str, list[NamingVariable]]


class NamingPreviewItem(BaseModel):
    track_id: str
    track_number: int | None = None
    output_path: str
    output_dir: str
    output_name: str


class JobNamingPreviewResponse(BaseModel):
    # False when no session is routed to the job yet: then there are no paths.
    routed: bool
    # The name of the session the paths come from; None when not routed.
    session_name: str | None = None
    job_output_dir: str
    job_output_name: str
    items: list[NamingPreviewItem]


class NamingValidateRequest(BaseModel):
    # Constraints/defaults mirror TemplatePreviewRequest and the session save
    # path (min_length=1; has_transcode_preset=True) so the same template
    # cannot validate here and then fail at save/preview.
    template: str = Field(min_length=1)
    media_type: MediaType
    has_transcode_preset: bool = True
    scope: TemplateScope = "main"


class NamingValidateResponse(BaseModel):
    valid: bool


class NamingPreviewRequest(BaseModel):
    template: str
    media_type: MediaType
    has_transcode_preset: bool = False
    scope: TemplateScope = "main"
    variables: dict[str, str] = {}


class NamingPreviewResponse(BaseModel):
    rendered: str


class ExtrasPresetSet(BaseModel):
    # One template per extra role, keyed by the role's value (trailer, featurette, ...).
    folders: dict[str, str]
    suffix: dict[str, str]


class ExtrasPresetVariants(BaseModel):
    # The presets for a session with a transcode preset and for one that only rips (which has no
    # `{transcode_slug}` or `{ext}`).
    transcode: ExtrasPresetSet
    rip_only: ExtrasPresetSet


class ExtrasPresetsResponse(BaseModel):
    # The editor's "Folders" and "Suffix" presets per media type: a film's go under the movie folder, a show's
    # under the show folder.
    movie: ExtrasPresetVariants
    tv: ExtrasPresetVariants
