#!/usr/bin/env python3
"""Write the connector's public address into every file that names it.

    python scripts/set_connector_url.py https://stoodfast-connector.<account-subdomain>.workers.dev
    python scripts/set_connector_url.py --show

Run it once the Worker is deployed and `wrangler deploy` has printed the address. Until then the
files carry a placeholder, in capitals so that it cannot be mistaken for a working address:

    https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev

It rewrites: the registry manifest, the listing texts, the OpenAPI document of the hosted API, the
server cards (listings/well-known/ and site-files/.well-known/) and the plugin manifests
(gemini-extension.json, plugin.json, mcp.json, listings/antigravity/plugin/).
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = "https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev"
STATE = ROOT / "listings" / "connector-url.txt"
# The guides (README, HOSTING, PUBLISHING, site-files/README) describe the placeholder and are left alone.
FILES = ["listings/mcp-registry/server.json", "listings/claude/listing.md", "listings/chatgpt/listing.md",
         "listings/gemini/listing.md", "openapi/build_openapi.py"]


def current() -> str:
    return STATE.read_text(encoding="utf-8").strip() if STATE.exists() else PLACEHOLDER


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    if sys.argv[1] == "--show":
        print(current())
        return 0
    new = sys.argv[1].rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9.-]+(?:\.YOUR-SUBDOMAIN\.workers\.dev)?", new) and new != PLACEHOLDER:
        print("the address must be an https origin, for example https://stoodfast-connector.example.workers.dev")
        return 2
    old = current()
    changed = []
    for rel in FILES:
        path = ROOT / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        if old in text and old != new:
            path.write_text(text.replace(old, new), encoding="utf-8")
            changed.append(rel)
    STATE.write_text(new + "\n", encoding="utf-8")
    subprocess.run([sys.executable, str(ROOT / "openapi" / "build_openapi.py")], check=True, capture_output=True)
    for target in ("listings/well-known", "site-files/.well-known"):
        subprocess.run(["node", "scripts/write-server-card.ts", new, str(ROOT / target)], check=True, cwd=ROOT / "worker",
                       capture_output=True)
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build_plugin_files.py")], check=True, capture_output=True)
    print(f"connector address: {new}\nrewritten: {', '.join(changed) or 'nothing (already set)'}; regenerated the OpenAPI "
          "document and the server cards")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
