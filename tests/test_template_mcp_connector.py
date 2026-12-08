"""A scaffolded workspace must be Claude-Science-ready: it ships a `.mcp.json`
declaring the `viva-local` MCP connector, and its agent docs tell an agent how
to drive it.

`template/.mcp.json` is a STATIC (non-`.j2`) file. `template-init.sh` only runs
sed substitution over `*.j2` files; every other file under `template/` is copied
through verbatim by `mv template/* .` (dotglob is set, so the leading-dot name
moves too). So the file the workspace gets at its root is exactly this one — no
render step — which is why it carries no template placeholders.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parent / "template"
MCP_JSON = TEMPLATE / ".mcp.json"


def test_mcp_json_is_static_not_templated():
    """It must be copied through verbatim, so a `.mcp.json.j2` must NOT exist."""
    assert MCP_JSON.is_file(), f"template ships no .mcp.json at {MCP_JSON}"
    assert not (TEMPLATE / ".mcp.json.j2").exists(), (
        ".mcp.json must be a static file copied through as-is, not a rendered .j2"
    )


def test_mcp_json_declares_viva_local_connector():
    """The scaffolded workspace's `.mcp.json` declares exactly the viva-local
    stdio connector, invoked install-independently via `uv run --with fastmcp`."""
    data = json.loads(MCP_JSON.read_text(encoding="utf-8"))
    servers = data.get("mcpServers", {})
    assert "viva-local" in servers, f"no viva-local entry in .mcp.json: {data}"

    entry = servers["viva-local"]
    assert entry.get("command") == "uv", entry
    args = entry.get("args", [])
    # Portable, install-independent form: self-provisions fastmcp and runs the
    # workbench's `mcp` subcommand over this workspace.
    assert "fastmcp>=4.0" in args, args
    assert "vivarium-workbench" in args, args
    assert "mcp" in args, args
    assert args[-2:] == ["--workspace", "."], args


def test_agent_docs_orient_the_agent_to_the_connector():
    """AGENTS.md and the first-run guide must point an agent at viva-local + its
    `orient` tool (the orientation half of Claude-Science-readiness)."""
    for doc in (TEMPLATE / "AGENTS.md.j2",
                TEMPLATE / "docs" / "first-run-agent-guide.md.j2"):
        text = doc.read_text(encoding="utf-8")
        assert "viva-local" in text, f"{doc.name} does not mention the viva-local connector"
        assert "`orient`" in text, f"{doc.name} does not mention the orient tool"
        assert "docs/claude-science.md" in text, f"{doc.name} does not link the Claude Science guide"
