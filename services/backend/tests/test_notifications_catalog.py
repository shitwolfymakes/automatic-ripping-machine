from arm_backend.notifications import catalog as cat


class _FakePlugin:
    def __init__(self, *, scheme, name, tokens=None, args=None, url="https://docs", setup_url=None):
        self.secure_protocol = scheme
        self.protocol = None
        self.service_name = name
        self.service_url = url
        self.setup_url = setup_url
        self.template_tokens = tokens or {}
        self.template_args = args or {}


class _FakeManager:
    def __init__(self, plugins):
        self._plugins = plugins

    def load_modules(self):
        return None

    def plugins(self):
        return self._plugins


def _patch(monkeypatch, plugins):
    cat.build_catalog.cache_clear()
    monkeypatch.setattr(cat, "_get_manager", lambda: _FakeManager(plugins))


def test_catalog_builds_required_and_advanced(monkeypatch) -> None:
    p = _FakePlugin(
        scheme="discord",
        name="Discord",
        tokens={"webhook_id": {"name": "Webhook ID", "type": "string", "required": True, "private": True}},
        args={"format": {"name": "Format", "type": "choice:string", "values": ["text", "markdown"], "default": "text"}},
    )
    _patch(monkeypatch, [p])
    c = cat.build_catalog()
    svc = c["services"][0]
    assert svc["id"] == "discord"
    assert svc["name"] == "Discord"
    assert svc["required_fields"][0] == {
        "key": "webhook_id",
        "label": "Webhook ID",
        "type": "string",
        "private": True,
        "required": True,
    }
    adv = svc["advanced_fields"][0]
    assert adv["type"] == "choice"
    assert adv["values"] == ["markdown", "text"]
    assert adv["default"] == "text"


def test_catalog_carries_the_apprise_setup_page(monkeypatch) -> None:
    p = _FakePlugin(scheme="discord", name="Discord", setup_url="https://appriseit.com/services/discord/")
    _patch(monkeypatch, [p])
    assert cat.build_catalog()["services"][0]["setup_url"] == "https://appriseit.com/services/discord/"


def test_catalog_falls_back_to_the_apprise_wiki_page(monkeypatch) -> None:
    p = _FakePlugin(scheme="jira", name="Jira")
    _patch(monkeypatch, [p])
    assert cat.build_catalog()["services"][0]["setup_url"] == "https://github.com/caronc/apprise/wiki/Notify_jira"


def test_catalog_blocklist_and_alias_skipped(monkeypatch) -> None:
    p = _FakePlugin(
        scheme="x",
        name="X",
        args={
            "verify": {"name": "v", "type": "bool"},
            "real": {"name": "r", "type": "string"},
            "alias": {"alias_of": "real"},
        },
    )
    _patch(monkeypatch, [p])
    c = cat.build_catalog()
    keys = [f["key"] for f in c["services"][0]["advanced_fields"]]
    assert keys == ["real"]


def test_no_live_service_exposes_delivery_control_args() -> None:
    """apprise gives every plugin `optional` (reports a failed delivery as
    SUCCESS), `retry`/`wait` (repeat a send inside the sequential dispatch
    loop) and `redirect` (HTTP transport); none reach the channel form."""
    cat.build_catalog.cache_clear()
    blocked = {"optional", "retry", "wait", "redirect"}
    exposed = {
        (svc["id"], f["key"])
        for svc in cat.build_catalog()["services"]
        for f in svc["advanced_fields"]
        if f["key"] in blocked
    }
    assert exposed == set()


def test_catalog_dedup_and_featured(monkeypatch) -> None:
    p1 = _FakePlugin(scheme="discord", name="Discord")
    p2 = _FakePlugin(scheme="discord", name="Discord dup")
    p3 = _FakePlugin(scheme="zzz", name="Zzz")
    _patch(monkeypatch, [p1, p2, p3])
    c = cat.build_catalog()
    ids = [s["id"] for s in c["services"]]
    assert ids.count("discord") == 1
    assert c["featured"] == ["discord"]  # only featured ids that exist
    # services sorted by name (lowercased): "Discord" before "Zzz"
    assert ids == ["discord", "zzz"]


def test_catalog_skips_plugin_with_no_scheme(monkeypatch) -> None:
    p = _FakePlugin(scheme=None, name="NoScheme")
    p.protocol = None
    _patch(monkeypatch, [p])
    c = cat.build_catalog()
    assert c["services"] == []


def test_catalog_unwraps_enum_default_value(monkeypatch) -> None:
    # a default carrying a ``.value`` (apprise enum-ish) is unwrapped -> line 53
    class _Enumish:
        value = "html"

    p = _FakePlugin(
        scheme="x",
        name="X",
        args={"format": {"name": "Format", "type": "string", "default": _Enumish()}},
    )
    _patch(monkeypatch, [p])
    c = cat.build_catalog()
    assert c["services"][0]["advanced_fields"][0]["default"] == "html"


def test_catalog_normalizes_plain_type_and_list_scheme(monkeypatch) -> None:
    # scheme as a list -> _service_id takes [0]; plain "string" advanced type -> passthrough
    p = _FakePlugin(
        scheme=["multi", "multis"],
        name="Multi",
        args={"token": {"name": "Token", "type": "string"}},
    )
    _patch(monkeypatch, [p])
    c = cat.build_catalog()
    svc = c["services"][0]
    assert svc["id"] == "multi"  # list scheme -> first element
    assert svc["advanced_fields"][0]["type"] == "string"  # plain type passthrough


def test_catalog_skips_plugin_that_raises(monkeypatch) -> None:
    bad = _FakePlugin(scheme="bad", name="Bad")

    # template_tokens that raises on .items()
    class _Boom:
        def items(self):
            raise RuntimeError("boom")

    bad.template_tokens = _Boom()
    good = _FakePlugin(scheme="good", name="Good")
    _patch(monkeypatch, [bad, good])
    c = cat.build_catalog()
    assert [s["id"] for s in c["services"]] == ["good"]


def test_featured_notify_fields_match_the_live_apprise_catalog() -> None:
    """The docs registry declares each featured service's fields without importing
    Apprise; this holds that list to the catalog the real Apprise plugins build."""
    from arm_common.field_docs import FEATURED_NOTIFY_FIELDS

    cat.build_catalog.cache_clear()
    try:
        services = {s["id"]: s for s in cat.build_catalog()["services"]}
    finally:
        cat.build_catalog.cache_clear()
    assert list(FEATURED_NOTIFY_FIELDS) == cat.FEATURED_SERVICES
    # Field order follows Apprise's template args, which a version bump may
    # reorder without changing coverage, so the fields compare as sets.
    live = {
        sid: {f["key"] for f in services[sid]["required_fields"] + services[sid]["advanced_fields"]}
        for sid in cat.FEATURED_SERVICES
    }
    assert live == {sid: set(keys) for sid, keys in FEATURED_NOTIFY_FIELDS.items()}
