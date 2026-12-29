"""Every metadata provider: importing this package registers each provider package's spec, in `_MODULES` order
(the order the `*_sources` setting defaults follow). A new provider is one package here plus its name below."""

from importlib import import_module

_MODULES = ("tmdb", "omdb", "tvmaze", "tvdb", "musicbrainz", "arm_server", "thediscdb")

for _name in _MODULES:
    import_module(f"{__name__}.{_name}")
