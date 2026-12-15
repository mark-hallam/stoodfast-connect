"""Versions, plugin manifests and icons: each written by a script from one source, and checked here."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import zipfile

import pytest

from conftest import ROOT


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_set_version_writes_the_two_files_and_nothing_else(tmp_path):
    sv = script("set_version")
    for path, _pattern in sv.FILES:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / path, tmp_path / path)
    before = {p: (tmp_path / p).read_text() for p, _ in sv.FILES}
    old = sv.current(tmp_path)
    assert len(set(old.values())) == 1                                  # the two files agree
    sv.set_version("0.1.20261215", tmp_path)
    assert set(sv.current(tmp_path).values()) == {"0.1.20261215"}
    for path, text in before.items():                                    # only the version changed
        assert (tmp_path / path).read_text() == text.replace(f'"{old[path]}"', '"0.1.20261215"', 1)
    assert sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file()) == sorted(p for p, _ in sv.FILES)
    for bad in ("1.0", "v0.1.2", "0.1.2+local", "0.1.x", ""):
        with pytest.raises(ValueError):
            sv.set_version(bad, tmp_path)
    assert set(sv.current(tmp_path).values()) == {"0.1.20261215"}       # a refused version changes nothing


def test_versions_of_the_packages_are_in_step():
    js = json.loads((ROOT / "js/package.json").read_text())["version"]
    npx = json.loads((ROOT / "mcp-npx/package.json").read_text())
    assert npx["version"] == js and npx["dependencies"]["@stoodfast/formulas"] == f"^{js}"
    assert f'SERVER_VERSION = "{js}"' in (ROOT / "js/src/mcp.ts").read_text()
    assert f'__connector_version__ = "{js}"' in (ROOT / "python/src/stoodfast/__init__.py").read_text()
    mcp = (ROOT / "python/stoodfast-mcp/pyproject.toml").read_text()
    # stoodfast-mcp accepts only library releases that carry this connector code: the first is the one after 0.1.20261215
    assert 'dependencies = ["stoodfast[mpmath]>=0.1.20261215.post2,<0.2"]' in mcp and f'version = "{js}"' in mcp
    registry = json.loads((ROOT / "listings/mcp-registry/server.json").read_text())
    assert registry["version"] == js and {p["version"] for p in registry["packages"]} == {js}
    sv = script("set_version")
    assert sv.VERSION.match("0.1.20261215.post1") and sv.VERSION.match("0.1.20261216")


def test_plugin_manifests_are_what_the_script_gives_and_keep_to_their_formats():
    build = script("build_plugin_files")
    assert build.main(["--check"]) == 0
    version = json.loads((ROOT / "js/package.json").read_text())["version"]
    url = (ROOT / "listings/connector-url.txt").read_text().strip() + "/mcp"
    short = re.search(r"## Short description[^\n]*\n\n([^\n]+)", (ROOT / "listings/descriptions.md").read_text()).group(1)
    gemini = json.loads((ROOT / "gemini-extension.json").read_text())                    # at the very top of the repository
    assert gemini == {"name": "stoodfast", "version": version, "description": short, "mcpServers": {"stoodfast": {"httpUrl": url}}}
    plugin = json.loads((ROOT / "plugin.json").read_text())
    assert plugin["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    assert set(plugin) <= {"$schema", "name", "version", "description", "author", "homepage", "repository", "license", "keywords", "extensions"}
    assert set(plugin["author"]) <= {"name", "email", "url"} and "email" not in plugin["author"]
    assert re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", plugin["name"]) and plugin["version"] == version and plugin["description"] == short
    mcp = json.loads((ROOT / "mcp.json").read_text())
    assert mcp == {"$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
                   "mcpServers": {"stoodfast": {"type": "streamable-http", "url": url}}}
    folder = ROOT / "listings/antigravity/plugin"
    native = json.loads((folder / "plugin.json").read_text())
    assert native["$schema"] == "https://antigravity.google/schemas/v1/plugin.json" and native["displayName"] == "Stoodfast"
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", native["name"]) and native["version"] == version
    assert len(native["suggestedPrompts"]) == 3 and (folder / native["logo"]).is_file() and (folder / "README.md").is_file()
    assert json.loads((folder / "mcp_config.json").read_text()) == {"mcpServers": {"stoodfast": {"url": url}}}
    for text in (json.dumps(gemini), json.dumps(plugin), json.dumps(mcp), json.dumps(native), (folder / "README.md").read_text()):
        assert "YOUR-SUBDOMAIN" not in text and "TODO" not in text and "PAGE TO CREATE" not in text


def test_the_chatgpt_package_is_only_built_with_every_required_address(tmp_path):
    build = script("build_plugin_files")
    facts = build.facts()
    for category, support, terms in ((None, None, None), ("Education", None, "https://example.com/terms/"),
                                     ("Education", "http://example.com/support/", "https://example.com/terms/"),
                                     ("", "https://example.com/support/", "https://example.com/terms/")):
        with pytest.raises(SystemExit):
            build.chatgpt_zip(facts, tmp_path / "no.zip", category, support, terms)
    assert not (tmp_path / "no.zip").exists()
    out = tmp_path / "stoodfast.zip"
    build.chatgpt_zip(facts, out, "Education", "https://example.com/support/", "https://example.com/terms/")
    with zipfile.ZipFile(out) as z:
        assert sorted(z.namelist()) == ["stoodfast/assets/icon.png", "stoodfast/assets/logo.png", "stoodfast/mcp.json", "stoodfast/plugin.json"]
        plugin, mcp = json.loads(z.read("stoodfast/plugin.json")), json.loads(z.read("stoodfast/mcp.json"))
    face = plugin["extensions"]["com.openai"]["interface"]
    assert len(face["displayName"]) <= 30 and len(face["shortDescription"]) <= 30 and len(face["longDescription"]) <= 4000
    assert face["supportURL"] == "https://example.com/support/" and face["termsOfServiceURL"] == "https://example.com/terms/"
    assert len(face["defaultPrompt"]) == 3 and all(len(p) <= 128 for p in face["defaultPrompt"])
    assert mcp["mcpServers"]["stoodfast"]["extensions"] == {"com.openai": {"auth": {"type": "none"}}}


def test_png_icons_are_drawn_from_the_svg_and_stay_small():
    icons = script("build_icons")
    assert icons.main(["build_icons.py", "--check"]) == 0
    for name, pixels, _fill in icons.OUTPUTS:
        data = (ROOT / "listings/icons" / name).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(data[16:20], "big") == pixels == int.from_bytes(data[20:24], "big")
        assert len(data) < 100_000
    with pytest.raises(ValueError):
        icons.strokes("M0 0c1 1 2 2 3 3")                               # a curve is not something it draws
