import json

import pytest

from cami import nicknames as nk


@pytest.fixture
def rt(tmp_path):
    return tmp_path / "runtime" / "nicknames.json"


def test_repo_github_fixture(tmp_path, rt):
    projects = tmp_path / "projects"
    (projects / "filing-intel").mkdir(parents=True)
    (projects / "klaus").mkdir()
    r = nk.resolve("my filing-intel GitHub", projects_dir=projects, runtime_path=rt)
    assert r["url"] == "https://github.com/your-name/filing-intel"
    assert nk.resolve("github klaus", projects_dir=projects, runtime_path=rt)["url"].endswith("/klaus")


def test_plain_github_is_profile(rt):
    assert nk.resolve("GitHub", runtime_path=rt)["url"] == "https://github.com/your-name"


def test_canvas(rt):
    assert nk.resolve("Canvas", runtime_path=rt) == {
        "kind": "site", "name": "Canvas", "url": "https://canvas.example.edu"}
    assert nk.resolve("the canvass", runtime_path=rt)["name"] == "Canvas"  # typo


def test_vs_code_app(rt):
    assert nk.resolve("VS Code", runtime_path=rt) == {
        "kind": "app", "name": "VS Code", "app": "Visual Studio Code"}


def test_notion_site_vs_app(rt):
    assert nk.resolve("Notion", runtime_path=rt)["kind"] == "site"
    assert nk.resolve("Notion app", runtime_path=rt)["app"] == "Notion"
    assert nk.resolve("Notion", context="on my mac", runtime_path=rt)["kind"] == "app"


def test_figma_learned_and_persisted(rt):
    r = nk.resolve("Figma", runtime_path=rt)
    assert r == {"kind": "site", "name": "Figma", "url": "https://figma.com", "learned": True}
    assert json.loads(rt.read_text())["sites"]["Figma"] == "https://figma.com"
    assert "learned" not in nk.resolve("figma", runtime_path=rt)  # known now


def test_odd_names_not_inferred(rt):
    assert nk.resolve("that thing from last week", runtime_path=rt)["kind"] == "unknown"
    assert nk.resolve("rm -rf", runtime_path=rt)["kind"] == "unknown"
    assert not rt.exists()


def test_ambiguous(rt):
    nk.learn("Docs One", "https://one.example.com", runtime_path=rt)
    nk.learn("Docs Two", "https://two.example.com", runtime_path=rt)
    r = nk.resolve("Docs", runtime_path=rt)
    assert r["kind"] == "ambiguous"
    assert r["candidates"] == ["Docs One", "Docs Two"]


def test_learn_rejects_http(rt):
    with pytest.raises(ValueError):
        nk.learn("x", "http://x.com", runtime_path=rt)


def test_seed_urls_https():
    seed = json.loads(nk.SEED_PATH.read_text())
    assert seed["sites"] and all(u.startswith("https://") for u in seed["sites"].values())
