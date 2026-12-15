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
    assert len(index) >= 142                                       # the bundled copy grows with the site
    for n in range(1, 6):
        validator(STATIC, "ClaimsIndexPart").validate(json.loads((site / f"claims/index.{n}.json").read_text()))
    validator(STATIC, "ClaimWords").validate(json.loads((site / "claims/words.json").read_text()))
    for path in sorted((site / "claims").glob("words.*.json")):
        validator(STATIC, "ClaimWordsPart").validate(json.loads(path.read_text()))
    for name in ("formulas/aliases.json", "formulas/keywords/index.json"):
        validator(STATIC, "ShardListing").validate(json.loads((site / name).read_text()))


def _contract_check():
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_contract", ROOT / "scripts" / "check_contract.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_contract_check_passes_on_the_fixture_site_and_names_what_is_wrong_when_a_file_drifts(tmp_path, capsys):
    import shutil
    check = _contract_check()
    assert check.main([str(FIXTURES / "site"), "--partial"]) == 0
    assert "PASS" in capsys.readouterr().out
    site = tmp_path / "site"

    def broken(change) -> str:
        shutil.rmtree(site, ignore_errors=True)
        shutil.copytree(FIXTURES / "site", site)
        change()
        assert check.main([str(site), "--partial"]) == 1
        return capsys.readouterr().out

    def edit(path, how):
        data = json.loads((site / path).read_text())
        how(data)
        (site / path).write_text(json.dumps(data))

    # the change that broke the connector: the index loses its shape
    out = broken(lambda: edit("claims/index.json", lambda d: (d.pop("parts"), d.pop("split"))))
    assert "FAIL claims/index.json" in out and "matches 0 of the 2 shapes" in out
    # an absolute error written as a percent
    out = broken(lambda: edit("claims/as-17-3-36-elliptic-e.json", lambda d: d["accuracy"].update(percent_text="<= 0.0000016%")))
    assert "FAIL claims/as-17-3-36-elliptic-e.json" in out and "percent" in out
    # a certified constant given a label
    out = broken(lambda: edit("claims/blasius-fpp0.json", lambda d: d.update(label="holds")))
    assert "FAIL claims/blasius-fpp0.json" in out
    # a label the rule does not define; a file and the index that disagree
    out = broken(lambda: edit("claims/colebrook-haaland.json", lambda d: d.update(label="fine")))
    assert "does not match" in out and "in the claims index" in out
    # a part that does not hold what the index says; an audit with no file; a word that names no audit
    out = broken(lambda: edit("claims/index.2.json", lambda d: d["claims"].pop(sorted(d["claims"])[0])))
    assert "FAIL claims/index.2.json" in out and "count" in out
    out = broken(lambda: (site / "claims/cooper-jacob.json").unlink())
    assert "FAIL claims/cooper-jacob.json: the file is missing" in out
    out = broken(lambda: edit("claims/words.1.json", lambda d: d["words"][sorted(d["words"])[3]].append("no-such-audit")))
    assert "names the audit 'no-such-audit'" in out
    # a formula record: a statement without its status; a record that is not valid JSON
    out = broken(lambda: edit("formulas/kepler.json", lambda d: d.update(kind="identity")))
    assert "FAIL formulas/kepler.json" in out and "'statement' is missing" in out
    out = broken(lambda: (site / "formulas/kepler.json").write_text('{"id": "kepler", "x": Infinity}'))
    assert "not valid JSON" in out
    # an undeclared field is a note, and a failure only when asked
    shutil.rmtree(site)
    shutil.copytree(FIXTURES / "site", site)
    edit("formulas/kepler.json", lambda d: d.update(brand_new_field=1))
    assert check.main([str(site), "--partial"]) == 0 and "brand_new_field (1 records)" in capsys.readouterr().out
    assert check.main([str(site), "--partial", "--strict"]) == 1
    capsys.readouterr()
    assert check.main([str(site), "--partial", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_the_contract_checks_own_validator_agrees_with_the_jsonschema_library():
    """The check uses a small validator of its own so that the site's build needs nothing installed. It must reach
    the same verdict as the reference implementation on real files and on files with something wrong."""
    check = _contract_check()
    site = FIXTURES / "site"
    cases = [("Claim", p) for p in sorted((site / "claims").glob("*.json")) if not p.name.startswith(("index", "words"))]
    cases += [("Formula", p) for p in sorted((site / "formulas").glob("*.json"))
              if p.name not in ("catalog.json", "graph.json", "aliases.json", "lookup.json")]
    cases += [("ClaimsIndex", site / "claims/index.json"), ("ClaimsIndexPart", site / "claims/index.1.json"),
              ("ClaimWords", site / "claims/words.json"), ("Catalog", site / "formulas/catalog.json"), ("SiteSummary", site / "stoodfast.json")]
    spoil = [lambda d: d.pop(sorted(d)[0]), lambda d: d.update(id=5), lambda d: d.update(kind="identity"), lambda d: d.update(error_kind="absolute"),
             lambda d: d.update(label=None), lambda d: d.update(accuracy="good"), lambda d: d.update(claims={"Bad Key": {}}),
             lambda d: d.update(fields="x"), lambda d: d.update(results=[]), lambda d: d.update(parts=[]), lambda d: d.update(count="3")]
    agreed = bad = 0
    for name, path in cases:
        value = json.loads(path.read_text())
        variants = [value]
        for change in spoil:
            copy = json.loads(json.dumps(value))
            change(copy)
            variants.append(copy)
        for v in variants:
            reference = not list(validator(STATIC, name).iter_errors(v))
            mine = not check.validate(v, {"$ref": f"#/components/schemas/{name}"}, STATIC)
            assert mine == reference, (name, path.name, check.validate(v, {"$ref": f"#/components/schemas/{name}"}, STATIC)[:3])
            agreed += 1
            bad += not reference
    assert agreed > 2000 and bad > 800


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
