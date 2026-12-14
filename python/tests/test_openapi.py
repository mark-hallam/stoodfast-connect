"""The OpenAPI documents: well-formed, in step with the spec, and true of the real data.

Every formula record in the bundled snapshot (the whole library) is validated
against the schemas, so the description cannot drift from what the site serves.
"""
from __future__ import annotations

import json

import pytest

from conftest import FIXTURES, ROOT

jsonschema = pytest.importorskip("jsonschema")

STATIC = json.loads((ROOT / "openapi/openapi.json").read_text(encoding="utf-8"))
CONNECTOR = json.loads((ROOT / "openapi/openapi-connector.json").read_text(encoding="utf-8"))


def validator(doc: dict, name: str):
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$ref": f"#/components/schemas/{name}",
              "components": doc["components"]}
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def test_documents_are_openapi_3_1_and_built_from_the_current_sources():
    import subprocess
    import sys
    before = {n: (ROOT / "openapi" / n).read_text() for n in ("openapi.json", "openapi-connector.json")}
    subprocess.run([sys.executable, str(ROOT / "openapi/build_openapi.py")], check=True, capture_output=True)
    for name, text in before.items():
        assert (ROOT / "openapi" / name).read_text() == text, f"openapi/{name} is out of date: run openapi/build_openapi.py"
    for doc in (STATIC, CONNECTOR):
        assert doc["openapi"] == "3.1.0" and doc["info"]["license"]["identifier"] == "CC-BY-4.0"
        assert "Stoodfast (stoodfast.com), by Mark Hallam" in doc["info"]["description"]
        ids = [op["operationId"] for p in doc["paths"].values() for op in p.values()]
        assert len(ids) == len(set(ids))
        for schema in doc["components"]["schemas"].values():
            jsonschema.Draft202012Validator.check_schema(schema)
    assert STATIC["servers"][0]["url"] == "https://stoodfast.com"


def test_every_ref_resolves():
    def refs(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "$ref":
                    yield v
                else:
                    yield from refs(v)
        elif isinstance(node, list):
            for v in node:
                yield from refs(v)
    for doc in (STATIC, CONNECTOR):
        for r in set(refs(doc)):
            assert r.startswith("#/components/schemas/") and r.split("/")[-1] in doc["components"]["schemas"], r


def test_examples_in_the_document_match_their_schemas():
    for path, item in STATIC["paths"].items():
        media = item["get"]["responses"]["200"]["content"].get("application/json")
        if media and "example" in media:
            schema = {**media["schema"], "components": STATIC["components"]}
            jsonschema.Draft202012Validator(schema).validate(media["example"])


def test_every_record_in_the_library_matches_the_formula_schema(lib):
    check = validator(STATIC, "Formula")
    entries, _fields, _doc = lib._catalog()
    bad = []
    for fid in entries:
        record, _ = lib.store.read_json(f"formulas/{fid}.json")
        errors = list(check.iter_errors(record))
        if errors:
            bad.append((fid, [f"{'/'.join(map(str, e.absolute_path))}: {e.message[:120]}" for e in errors[:3]]))
    assert not bad, bad[:5]
    assert len(entries) >= 1360


def test_catalogue_graph_claims_and_summary_match_their_schemas(lib):
    for path, name in (("formulas/catalog.json", "Catalog"), ("formulas/graph.json", "Graph"),
                       ("published-claims.json", "PublishedClaims"), ("stoodfast.json", "SiteSummary")):
        obj, _ = lib.store.read_json(path)
        errors = list(validator(STATIC, name).iter_errors(obj))
        assert not errors, (path, [f"{'/'.join(map(str, e.absolute_path))}: {e.message[:160]}" for e in errors[:5]])
    for fid in ("hall-factor", "kepler"):
        pure = json.loads((FIXTURES / "site/formulas/pure" / f"{fid}.json").read_text())
        validator(STATIC, "PureFile").validate(pure)


def test_the_sites_small_index_files_and_claims_match_their_schemas(lib):
    site = FIXTURES / "site"
    validator(STATIC, "Lookup").validate(json.loads((site / "formulas/lookup.json").read_text()))
    validator(STATIC, "ClaimsIndex").validate(json.loads((site / "claims/index.json").read_text()))
    checked = 0
    for folder in ("aliases", "keywords", "symbols", "alpha", "fields"):
        for path in sorted((site / "formulas" / folder).glob("*.json")):
            if path.name == "index.json":
                continue
            validator(STATIC, "SplitFile").validate(json.loads(path.read_text()))
            checked += 1
    assert checked > 60
    index, _about, _doc = lib._claims_index()
    for cid in index:                                              # every audit in the library
        claim, _ = lib._one_claim(cid)
        errors = list(validator(STATIC, "Claim").iter_errors(claim))
        assert not errors, (cid, [e.message[:160] for e in errors[:3]])
    assert len(index) == 33


def test_connector_document_is_generated_from_the_action_spec():
    spec = json.loads((ROOT / "spec/actions.json").read_text())
    assert sorted(CONNECTOR["paths"]) == sorted(f"/v1/{a['name']}" for a in spec["actions"])
    for a in spec["actions"]:
        item = CONNECTOR["paths"][f"/v1/{a['name']}"]
        assert item["get"]["description"] == a["description"]
        assert item["post"]["requestBody"]["content"]["application/json"]["schema"] == a["inputSchema"]
        assert sorted(p["name"] for p in item["get"]["parameters"]) == sorted(a["inputSchema"]["properties"])


def test_action_results_match_the_envelope_schema(lib):
    check = validator(CONNECTOR, "Envelope")
    for name, args in (("search_formulas", {"query": "hall"}), ("get_formula", {"id": "hall-factor"}), ("get_accuracy", {"id": "hall-factor"}),
                       ("cite_formula", {"id": "hall-factor"}), ("get_claims", {}), ("related_formulas", {"id": "hall-factor"}),
                       ("evaluate_formula", {"id": "hall-factor", "inputs": {"S": 1e-4}}), ("get_formula", {"id": "nope"})):
        check.validate(json.loads(json.dumps(lib.run(name, args))))


def test_the_site_files_folder_is_in_step_with_its_sources():
    """site-files/ is what gets copied onto the site: it must be the generated files, not stale copies."""
    assert (ROOT / "site-files/openapi.json").read_bytes() == (ROOT / "openapi/openapi.json").read_bytes()
    for icon in ("stoodfast.svg", "stoodfast-dark.svg", "stoodfast-mono.svg"):
        assert (ROOT / "site-files/icons" / icon).read_bytes() == (ROOT / "listings/icons" / icon).read_bytes()
    address = (ROOT / "listings/connector-url.txt").read_text().strip()
    card = json.loads((ROOT / "site-files/.well-known/mcp.json").read_text())
    assert card == json.loads((ROOT / "site-files/.well-known/mcp/server-card.json").read_text())
    assert card["transport"]["url"] == address + "/mcp" and card["authentication"] == {"required": False}
    assert card["license"]["data"] == "CC-BY-4.0"
    page = (ROOT / "site-files/privacy/index.html").read_text()
    assert "does not log or store" in page and "prefers-color-scheme: dark" in page and "http://" not in page.replace("http://www.w3.org", "")
    registry = json.loads((ROOT / "listings/mcp-registry/server.json").read_text())
    assert registry["remotes"][0]["url"] == address + "/mcp"
    assert {p["identifier"] for p in registry["packages"]} == {"stoodfast-mcp", "@stoodfast/mcp"}
    # each package carries the ownership marker the registry looks for
    assert "mcp-name: com.stoodfast/formulas" in (ROOT / "python/stoodfast-mcp/README.md").read_text()
    assert json.loads((ROOT / "mcp-npx/package.json").read_text())["mcpName"] == registry["name"] == "com.stoodfast/formulas"
