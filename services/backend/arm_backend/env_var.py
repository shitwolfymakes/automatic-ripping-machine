"""How the environment report lists one environment variable."""

from dataclasses import dataclass


@dataclass(frozen=True)
class EnvVar:
    """One environment variable in the environment report.

    `group` is the report group it is listed under. A `secret` value is masked. A `url` value is shown without its
    userinfo. `seed_of` is the DB setting the variable only seeds: a `CONFIG_FIELD_META` key, or "gpus" for
    ARM_GPUS. It is None when the variable is the live value.
    """

    group: str
    secret: bool = False
    url: bool = False
    seed_of: str | None = None
