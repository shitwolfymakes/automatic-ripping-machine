"""GET /api/metadata/providers lists every registered provider, so the UI learns providers instead of naming them."""
# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from tests._fakes import FakeSession
from tests.test_metadata_search_router import _auth, _make_app, _seed, signing_key  # noqa: F401


def _providers(signing_key: bytes) -> dict[str, dict]:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/metadata/providers", headers=_auth(token))
    assert r.status_code == 200, r.text
    return {p["id"]: p for p in r.json()}


def test_every_provider_is_listed_in_registration_order(signing_key: bytes) -> None:
    providers = _providers(signing_key)
    assert list(providers) == ["tmdb", "omdb", "tvmaze", "tvdb", "musicbrainz", "arm_server", "thediscdb"]


def test_a_provider_states_its_keys_kinds_capabilities_and_formats(signing_key: bytes) -> None:
    tmdb = _providers(signing_key)["tmdb"]
    assert tmdb == {
        "id": "tmdb",
        "label": "TMDb",
        "id_key": "tmdb",
        "id_label": "TMDb",
        "aux_id_keys": ["tmdb_kind"],
        "id_kind_key": "tmdb_kind",
        "kinds": ["movie", "tv"],
        "capabilities": ["search", "episodes", "fills_ids", "key_check"],
        "requires_key": "api_key",
        "detail_url_template": "https://www.themoviedb.org/{kind}/{id}",
        "id_format": "^[1-9]\\d{0,9}$",
        "settings_fields": [
            {
                "name": "api_key",
                "type": "secret",
                "label": "TMDb API key",
                "read_only": False,
                "help": "The Movie Database API key (free; recommended).",
                "signup_url": "https://www.themoviedb.org/settings/api",
                "doc_url": "https://developer.themoviedb.org/docs/getting-started",
                "disc_kinds": None,
            },
        ],
    }


def test_a_provider_states_its_switches_and_its_own_state(signing_key: bytes) -> None:
    fields = {f["name"]: f for f in _providers(signing_key)["thediscdb"]["settings_fields"]}
    # The snapshot folder comes from the environment: deployment configuration, not listed.
    assert list(fields) == ["enabled", "refresh_days", "refreshed_at"]
    assert (fields["enabled"]["type"], fields["enabled"]["disc_kinds"]) == ("bool", ["bluray", "uhd", "dvd"])
    assert (fields["refresh_days"]["type"], fields["refresh_days"]["read_only"]) == ("int", False)
    assert (fields["refreshed_at"]["type"], fields["refreshed_at"]["read_only"]) == ("datetime", True)
    assert fields["enabled"]["doc_url"] == "guide/configuring-arm#Identification"


def test_a_provider_without_ids_or_key_states_none(signing_key: bytes) -> None:
    providers = _providers(signing_key)
    assert providers["arm_server"]["id_key"] is None and providers["arm_server"]["id_label"] is None
    assert (providers["omdb"]["id_key"], providers["omdb"]["id_label"]) == ("imdb", "IMDb")
    assert providers["arm_server"]["capabilities"] == ["search", "fingerprints"]
    assert providers["omdb"]["capabilities"] == ["search", "key_check"]
    assert providers["thediscdb"]["capabilities"] == ["disc_map"]
    assert providers["tvmaze"]["requires_key"] is None
    assert providers["omdb"]["id_format"] == "^tt\\d{7,}$"


_UI_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "ui-neu"
    / "frontend"
    / "src"
    / "lib"
    / "__fixtures__"
    / "metadata-providers.json"
)


def test_the_ui_fixture_is_what_the_backend_answers(signing_key: bytes) -> None:
    """ui-neu tests run on a copy of this list; the copy must not drift from the registry."""
    assert json.loads(_UI_FIXTURE.read_text()) == list(_providers(signing_key).values())
