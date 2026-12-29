"""Learned browser workflows: discover -> compile -> 0-token replay -> self-heal -> gate.

Offline. The model is scripted. Most tests use a fake browser so they run anywhere; the
last one drives Klaus's real BrowserWorker over local fixture pages when a browser exists.
"""
from __future__ import annotations

import json
import re

import pytest

from cli import cadre_cli
from runtime import learned
from runtime.providers import LLMResponse, Provider, TokenUsage, ToolCall
from telemetry.otel import Tracer, load_spans
from telemetry.replay import replay_trace

HOME = "https://shop.test/"
PROMPT = 'find "blue lamp" in the shop catalog'


def el(role, name, **more):
    base = {"role": role, "name": name, "aria": "", "label": "", "testid": "", "field": "",
            "id": "", "css": f"body > {role}-{name}", "href": "", "submits": False, "formText": "",
            "nav": ""}
    return {**base, **more}


class Site:
    """Two pages. ``redesign()`` renames the catalog link and moves it."""

    def __init__(self):
        self.link = el("link", "Catalog", id="nav-cat", href="/catalog", nav=HOME + "catalog")
        self.pages = {
            HOME: ([self.link], "Welcome to the shop", {"Catalog": HOME + "catalog",
                                                        "Products": HOME + "catalog"}),
            HOME + "catalog": ([el("textbox", "Search items", field="q"),
                                el("button", "Buy now", id="buy"),
                                el("button", "Delete list", id="del")],
                               "Catalog listing", {}),
        }

    def redesign(self):
        self.link.update(name="Products", id="menu-products", css="body > nav > a")


class FakeDriver:
    def __init__(self, site):
        self.site, self.here, self.acted = site, "", []

    def open(self, url):
        self.here = url

    def url(self):
        return self.here

    def elements(self):
        rows = self.site.pages[self.here][0] if self.here else []
        return [{**e, "ref": i} for i, e in enumerate(rows, 1)]

    def text(self, ref=None):
        return self.site.pages[self.here][1]

    def act(self, op, ref, value=None):
        e = self.elements()[ref - 1]
        self.acted.append((op, e["name"], value))
        if op != "type":
            self.here = self.site.pages[self.here][2].get(e["name"], self.here)

    def close(self):
        pass


class Scripted(Provider):
    """Plays (tool, args) turns. ``"@name"`` as a ref means the element so named."""

    name, model = "mock", "mock-model"

    def __init__(self, *turns):
        self.turns, self.calls = list(turns), 0

    def chat(self, messages, tools=None, temperature=0.2, max_tokens=1024):
        self.calls += 1
        seen = messages[-1]["content"]
        turn = self.turns.pop(0)
        if isinstance(turn, str):  # a repair request: answer with the ref of that name
            found = re.search(rf'\[(\d+)\] \w+ "{turn}"', seen)
            content = json.dumps({"ref": int(found.group(1)) if found else None})
            return LLMResponse(content, self.model, self.name, usage=TokenUsage(50, 5))
        tool, args = turn
        if str(args.get("ref", "")).startswith("@"):
            name = re.escape(args["ref"][1:])
            args = {**args, "ref": int(re.search(rf'\[(\d+)\] [\w ]+ "{name}"', seen).group(1))}
        return LLMResponse("", self.model, self.name, [ToolCall(f"c{self.calls}", tool, args)],
                           TokenUsage(100, 10))


SEARCH = (("click", {"ref": "@Catalog"}),
          ("type", {"ref": "@Search items", "text": "blue lamp"}),
          ("finish", {"answer": "found", "proof": "Catalog listing"}))


def no_model(tier):
    raise AssertionError("a healthy replay must not create a model")


def discover(tmp_path, site, prompt=PROMPT, turns=SEARCH, **kw):
    store = learned.Store(tmp_path / "learned")
    res = learned.learn(prompt, driver=FakeDriver(site), provider=Scripted(*turns),
                        domains=["shop.test"], start_url=HOME, store=store,
                        tracer=Tracer(trace_file=tmp_path / "t.jsonl"), **kw)
    return res, store


def run(tmp_path, store, name, site, params, factory=no_model, **kw):
    driver = FakeDriver(site)
    res = learned.replay(store.load(name), driver=driver, params=params, store=store,
                         provider_factory=factory, tracer=Tracer(trace_file=tmp_path / "t.jsonl"),
                         **kw)
    return res, driver


def test_learn_compiles_from_trace_without_storing_values(tmp_path):
    res, store = discover(tmp_path, Site())
    assert (res.status, res.tokens) == ("done", 330)
    book = store.load(res.workflow)
    assert book["intent"] == 'find "{{p1}}" in the shop catalog'
    assert [s["op"] for s in book["steps"]] == ["open", "click", "type", "assert"]
    assert book == learned.compile_trace(load_spans(tmp_path / "t.jsonl", res.trace_id))
    assert store.index()[0]["domain"] == "shop.test"
    for f in (tmp_path / "t.jsonl", tmp_path / "learned" / f"{res.workflow}.json",
              tmp_path / "learned" / "index.json"):
        assert "blue lamp" not in f.read_text()


def test_replay_uses_no_model_and_takes_new_parameters(tmp_path):
    first, store = discover(tmp_path, Site())
    name, params = store.match('Please find "red chair" in the shop catalog.')
    assert (name, params) == (first.workflow, {"p1": "red chair"})
    res, driver = run(tmp_path, store, name, Site(), params)
    assert (res.status, res.tokens, res.healed) == ("done", 0, [])
    assert driver.acted[-1] == ("type", "Search items", "red chair")
    spans = load_spans(tmp_path / "t.jsonl", res.trace_id)
    assert not [s for s in spans if s["name"] == "llm.call"]
    assert "red chair" not in json.dumps(spans)
    assert replay_trace(trace_file=tmp_path / "t.jsonl", trace_id=res.trace_id).passed
    assert store.match("find the weather") is None
    assert store.match('find "x" in the shop catalog', domain="other.test") is None


def test_broken_selector_is_repaired_once_and_saved(tmp_path):
    first, store = discover(tmp_path, Site())
    site = Site()
    site.redesign()
    model = Scripted("Products")
    res, _ = run(tmp_path, store, first.workflow, site, {"p1": "desk"}, lambda tier: model)
    assert (res.status, res.healed, model.calls) == ("done", [1], 1)
    assert 0 < res.tokens < 100
    assert store.load(first.workflow)["version"] == 2
    again, _ = run(tmp_path, store, first.workflow, site, {"p1": "desk"})
    assert (again.status, again.tokens) == ("done", 0)


def test_failed_repair_leaves_the_playbook_alone(tmp_path):
    first, store = discover(tmp_path, Site())
    before = store.load(first.workflow)
    site = Site()
    site.redesign()
    res, driver = run(tmp_path, store, first.workflow, site, {"p1": "desk"},
                      lambda tier: Scripted("Nothing like it"))
    assert res.status == "failed" and driver.acted == []
    assert store.load(first.workflow) == before


@pytest.mark.parametrize("button", ["Buy now", "Delete list"])
def test_gate_stops_discovery_and_every_replay(tmp_path, button):
    turns = (("click", {"ref": "@Catalog"}), ("click", {"ref": f"@{button}"}))
    res, store = discover(tmp_path, Site(), "tidy the shop list", turns)
    assert res.status == "waiting-approval"
    again, driver = run(tmp_path, store, res.workflow, Site(), {})
    assert (again.status, again.tokens) == ("waiting-approval", 0)
    assert [a[1] for a in driver.acted] == ["Catalog"]
    asked = []
    said_no, driver = run(tmp_path, store, res.workflow, Site(), {},
                          approve=lambda q: asked.append(q) or False)
    assert asked and said_no.status == "waiting-approval" and len(driver.acted) == 1


@pytest.mark.parametrize("control", [
    el("button", "Complete order"), el("button", "Deactivate account"),
    el("button", "Continue"), el("checkbox", "Remember"), el("disclosure", "More"),
    el("link", "Next", href="#"), el("link", "Goodbye", href="javascript:go()"),
    el("link", "Deactivate account", href="/a", nav=HOME + "a"),
])
def test_gate_is_default_deny(tmp_path, control):
    site = Site()
    site.pages[HOME][0].append(control)
    res, _ = discover(tmp_path, site, "tidy up", (("click", {"ref": "@" + control["name"]}),))
    assert res.status == "waiting-approval", res.output


def test_choosing_from_a_dropdown_and_inventing_an_address_are_gated(tmp_path):
    site = Site()
    site.pages[HOME][0].append(el("select", "Action"))
    res, store = discover(tmp_path, site, "tidy up",
                          (("type", {"ref": "@Action", "text": "Close it"}),))
    assert res.status == "waiting-approval"
    again, driver = run(tmp_path, store, res.workflow, site, {"action": "Close it"})
    assert again.status == "waiting-approval" and driver.acted == []
    res, _ = discover(tmp_path, Site(), "look around", (("open", {"url": HOME + "account/x9"}),))
    assert res.status == "waiting-approval"


def test_gate_reads_the_live_page_not_the_playbook(tmp_path):
    """A repair that lands on a destructive control, or an edited file, is still gated."""
    first, store = discover(tmp_path, Site())
    site = Site()
    site.link.update(name="Delete account", id="x", css="y")
    res, driver = run(tmp_path, store, first.workflow, site, {"p1": "desk"},
                      lambda tier: Scripted("Delete account"))
    assert res.status == "waiting-approval" and driver.acted == []


def test_untrusted_origin_never_runs(tmp_path):
    res, store = discover(tmp_path, Site(), origin="email")
    assert res.status == "failed" and store.index() == []
    first, store = discover(tmp_path, Site())
    again, driver = run(tmp_path, store, first.workflow, Site(), {"p1": "x"}, origin="web")
    assert again.status == "failed" and driver.acted == []


def test_bare_cadre_matches_a_learned_workflow(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CADRE_LEARNED_DIR", str(tmp_path / "learned"))
    discover(tmp_path, Site())
    monkeypatch.setattr(learned, "KlausDriver", lambda domains: FakeDriver(Site()))
    trace = ["--trace-file", str(tmp_path / "t.jsonl")]
    assert cadre_cli.main(trace + ['find "rug" in the shop catalog']) == 0
    assert "[done]" in capsys.readouterr().out
    assert cadre_cli.main(trace + ["run", 'find "rug" in the shop catalog']) == 0
    assert "0 model tokens" in capsys.readouterr().out
    assert cadre_cli.main(["workflows"]) == 0
    assert "learned:" in capsys.readouterr().out


def test_real_klaus_browser_end_to_end(tmp_path, monkeypatch):
    """Run 1 discovers, run 2 replays with no model, then a redesign is repaired."""
    pytest.importorskip("playwright.sync_api")
    pytest.importorskip("dotenv")
    pages = tmp_path / "sites" / "shop.test"
    pages.mkdir(parents=True)
    link = '<html><body><h1>Welcome</h1><a id="{}" href="/catalog">{}</a></body></html>'
    (pages / "index.html").write_text(link.format("nav-cat", "Catalog"))
    (pages / "catalog.html").write_text(
        '<html><body><h1>Catalog listing</h1><form method="post" action="/order">'
        '<label>Search items <input name="q"></label><button>Send order</button></form></body></html>')

    def browser():
        return learned.KlausDriver(["shop.test"], sites=tmp_path / "sites")

    probe = browser()
    try:
        probe.open(HOME)
    except Exception as exc:
        pytest.skip(f"no browser: {str(exc)[:80]}")
    finally:
        probe.close()

    store = learned.Store(tmp_path / "learned")
    tracer = lambda: Tracer(trace_file=tmp_path / "t.jsonl")  # noqa: E731
    turns = SEARCH[:2] + (("click", {"ref": "@Send order"}),)
    driver = browser()
    first = learned.learn(PROMPT, driver=driver, provider=Scripted(*turns), domains=["shop.test"],
                          start_url=HOME, store=store, tracer=tracer())
    assert first.status == "waiting-approval", first.output
    assert driver.worker.submissions == []
    driver.close()

    def again(factory):
        driver = browser()
        try:
            res = learned.replay(store.load(first.workflow), driver=driver, store=store,
                                 params={"p1": "red chair"}, provider_factory=factory,
                                 tracer=tracer())
            assert driver.worker.submissions == []
            return res
        finally:
            driver.close()

    second = again(no_model)
    assert (second.status, second.tokens) == ("waiting-approval", 0), second.output
    (pages / "index.html").write_text(link.format("menu", "Products"))
    healed = again(lambda tier: Scripted("Products"))
    assert (healed.status, healed.healed) == ("waiting-approval", [1]), healed.output
    assert again(no_model).tokens == 0

    # A link is followed by address, so its click handler never runs; a button that is in
    # no form and has a harmless name is still not clicked without a yes.
    (pages / "index.html").write_text(
        '<html><body><a href="/catalog" onclick="location=\'/gone\';return false">Catalog</a>'
        '</body></html>')
    (pages / "catalog.html").write_text(
        '<html><body><h1>Catalog listing</h1>'
        '<button type="button" onclick="location=\'/gone\'">Goodbye</button></body></html>')
    driver = browser()
    try:
        res = learned.learn("say goodbye", driver=driver, domains=["shop.test"], start_url=HOME,
                            provider=Scripted(SEARCH[0], ("click", {"ref": "@Goodbye"})),
                            store=store, tracer=tracer())
        assert res.status == "waiting-approval", res.output
        assert driver.url() == HOME + "catalog"
    finally:
        driver.close()
