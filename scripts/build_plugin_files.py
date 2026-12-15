#!/usr/bin/env python3
"""Write the small manifest files that plugin directories read, all from one set of texts.

    python scripts/build_plugin_files.py            write the files
    python scripts/build_plugin_files.py --check    exit 1 if a file on disk is not what this script gives
    python scripts/build_plugin_files.py --chatgpt-zip OUT.zip --category NAME --support-url URL --terms-url URL
                                                    also build the ZIP that ChatGPT's plugin portal takes

One source for each fact, so the files cannot drift apart: the description is the short description in
listings/descriptions.md, the address is listings/connector-url.txt, the version is the version of the
JavaScript packages (js/package.json), the starter prompts are in listings/example-prompts.md.

Written (the format each directory documents is cited in listings/README.md):

    gemini-extension.json                      Gemini CLI extensions gallery (must be at the very top of the repository)
    plugin.json, mcp.json                      Agent Plugins 1.0.0: Cursor's marketplace, and the base of ChatGPT's ZIP
    listings/antigravity/plugin/               Antigravity Marketplace: plugin.json, mcp_config.json, README.md, assets/logo.png

Not written until the owner has them: ChatGPT's listing needs a support page, a terms page and a category
chosen in its dashboard. --chatgpt-zip takes those three and refuses to build without them, so a package
with a placeholder in it can never be uploaded.

Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "stoodfast"
DISPLAY_NAME = "Stoodfast"
AUTHOR = {"name": "Mark Hallam", "url": "https://stoodfast.com"}
HOMEPAGE = "https://stoodfast.com"
PRIVACY = "https://stoodfast.com/privacy/"
REPOSITORY = "https://github.com/mark-hallam/stoodfast-connect"
CODE_LICENSE = "Apache-2.0"
BRAND_COLOUR = "#0A84FF"
PADDED_LOGO = "listings/icons/stoodfast-512-padded.png"
PLAIN_LOGO = "listings/icons/stoodfast-1024.png"
# the three starter prompts, by their number in listings/example-prompts.md
PROMPTS = (6, 10, 12)


def section(text: str, heading: str) -> str:
    m = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    if not m:
        raise SystemExit(f"listings/descriptions.md has no section starting with '## {heading}'")
    return m.group(1).strip()


def facts() -> dict:
    descriptions = (ROOT / "listings/descriptions.md").read_text(encoding="utf-8")
    prompts_text = (ROOT / "listings/example-prompts.md").read_text(encoding="utf-8")
    prompts = []
    for n in PROMPTS:
        m = re.search(rf'^{n}\. "([^"]+)"', prompts_text, re.M)
        if not m:
            raise SystemExit(f"listings/example-prompts.md has no prompt {n}")
        prompts.append(m.group(1))
    keywords = [k.strip().lower().replace(" ", "-") for k in section(descriptions, "Keywords").replace("\n", " ").split(",")]
    long_text = re.sub(r"\*+", "", section(descriptions, "Long description"))
    long_text = re.sub(r"(?<!\n)\n(?!\n|- )", " ", long_text)            # unwrap lines; keep paragraphs and list items
    return {"description": section(descriptions, "Short description"), "long": re.sub(r"\n +", " ", long_text),
            "keywords": keywords, "prompts": prompts,
            "url": (ROOT / "listings/connector-url.txt").read_text(encoding="utf-8").strip() + "/mcp",
            "version": json.loads((ROOT / "js/package.json").read_text(encoding="utf-8"))["version"]}


def dump(obj) -> bytes:
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def agent_plugin(f: dict) -> dict:
    return {"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json", "name": NAME, "version": f["version"],
            "description": f["description"], "author": AUTHOR, "homepage": HOMEPAGE, "repository": REPOSITORY,
            "license": CODE_LICENSE, "keywords": f["keywords"]}


def agent_mcp(f: dict) -> dict:
    return {"$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
            "mcpServers": {NAME: {"type": "streamable-http", "url": f["url"]}}}


ANTIGRAVITY_README = """# Stoodfast

{description}

Stoodfast (https://stoodfast.com) is a public library of science and engineering formulas in exact form. This
plugin connects the hosted, read-only Stoodfast connector at {url}. It needs no account and no key.

## Tools

- `search_formulas`: find a formula by name, symbol, quantity, field or free text
- `get_formula`: one formula in full: exact definition, forms, symbols, test values
- `evaluate_formula`: compute a formula for given inputs, checked against the record's test values
- `get_accuracy`: how accurate a formula is, and on what evidence
- `get_claims`: audits of the accuracy quoted for published everyday formulas
- `cite_formula`: BibTeX, plain text and CSL-JSON
- `related_formulas`: neighbours in the relationship graph

## Try

{prompts}

Data: CC BY 4.0, credit "Stoodfast (stoodfast.com), by Mark Hallam". Connector code: Apache-2.0
({repository}). Privacy: {privacy}
"""


def files(f: dict) -> dict:
    """Path (from the top of the repository) to bytes."""
    antigravity = {"$schema": "https://antigravity.google/schemas/v1/plugin.json", "name": NAME, "displayName": DISPLAY_NAME,
                   "version": f["version"], "description": f["description"], "logo": "assets/logo.png",
                   "suggestedPrompts": f["prompts"], "author": AUTHOR, "homepage": HOMEPAGE, "repository": REPOSITORY,
                   "license": CODE_LICENSE, "keywords": f["keywords"]}
    readme = ANTIGRAVITY_README.format(description=f["description"], url=f["url"], repository=REPOSITORY, privacy=PRIVACY,
                                       prompts="\n".join(f'- "{p}"' for p in f["prompts"]))
    folder = "listings/antigravity/plugin/"
    return {
        "gemini-extension.json": dump({"name": NAME, "version": f["version"], "description": f["description"],
                                       "mcpServers": {NAME: {"httpUrl": f["url"]}}}),
        "plugin.json": dump(agent_plugin(f)),
        "mcp.json": dump(agent_mcp(f)),
        folder + "plugin.json": dump(antigravity),
        folder + "mcp_config.json": dump({"mcpServers": {NAME: {"url": f["url"]}}}),
        folder + "README.md": readme.encode("utf-8"),
        folder + "assets/logo.png": (ROOT / PADDED_LOGO).read_bytes(),
    }


def chatgpt_zip(f: dict, out: Path, category: str, support_url: str, terms_url: str) -> None:
    for label, value in (("--support-url", support_url), ("--terms-url", terms_url)):
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+(/[^\s]*)?", value or ""):
            raise SystemExit(f"{label} must be an https address of a page that exists")
    if not (category or "").strip():
        raise SystemExit("--category must be the category title chosen in the dashboard")
    if len(f["long"]) > 4000 or any(len(p) > 128 for p in f["prompts"]):
        raise SystemExit("the long description (4000) or a starter prompt (128) is over ChatGPT's length limit")
    manifest = agent_plugin(f)
    manifest["extensions"] = {"com.openai": {"interface": {
        "displayName": DISPLAY_NAME, "shortDescription": "Verified science formulas", "longDescription": f["long"],
        "developerName": AUTHOR["name"], "category": category.strip(),
        "capabilities": ["Search formulas", "Read exact definitions", "Evaluate formulas", "Check accuracy and evidence", "Cite formulas"],
        "websiteURL": HOMEPAGE, "supportURL": support_url, "privacyPolicyURL": PRIVACY, "termsOfServiceURL": terms_url,
        "defaultPrompt": f["prompts"], "brandColor": BRAND_COLOUR,
        "composerIcon": "./assets/icon.png", "logo": "./assets/logo.png"}}}
    mcp = agent_mcp(f)
    mcp["mcpServers"][NAME]["extensions"] = {"com.openai": {"auth": {"type": "none"}}}     # no sign-in
    logo = (ROOT / PLAIN_LOGO).read_bytes()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in ((f"{NAME}/plugin.json", dump(manifest)), (f"{NAME}/mcp.json", dump(mcp)),
                           (f"{NAME}/assets/logo.png", logo), (f"{NAME}/assets/icon.png", logo)):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    print(f"wrote {out} ({out.stat().st_size} bytes): plugin.json, mcp.json, assets/logo.png, assets/icon.png")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 1 if a file on disk differs from what this script gives")
    ap.add_argument("--chatgpt-zip", metavar="OUT.zip", help="also build the ZIP for ChatGPT's plugin portal")
    ap.add_argument("--category", help="for --chatgpt-zip: the category title chosen in the dashboard")
    ap.add_argument("--support-url", help="for --chatgpt-zip: the https address of the support page")
    ap.add_argument("--terms-url", help="for --chatgpt-zip: the https address of the terms of service page")
    args = ap.parse_args(argv)
    f = facts()
    wanted = files(f)
    if args.check:
        stale = [p for p, data in wanted.items() if not (ROOT / p).is_file() or (ROOT / p).read_bytes() != data]
        print("plugin files are up to date" if not stale else f"out of date: {', '.join(stale)}; run scripts/build_plugin_files.py")
        return 1 if stale else 0
    for path, data in wanted.items():
        target = ROOT / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        print(f"{path}: {len(data)} bytes")
    if args.chatgpt_zip:
        chatgpt_zip(f, Path(args.chatgpt_zip), args.category, args.support_url, args.terms_url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
