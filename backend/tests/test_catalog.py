"""The connection catalog's pins: every ``npx`` and ``uvx`` entry names an exact version, what
counts as one for each launcher, and the warning a custom connection gets without one.
"""

from __future__ import annotations

import pytest

from exradius import catalog
from exradius.schemas.project_config import parse_config

MINIMAL = """\
version: 2
project: {slug: p}
agents:
  a: {environment: a}
environments:
  a:
    connections: []
"""

PINS = {
    "gitlab": "@zereight/mcp-gitlab@2.3.14",
    "slack": "@zencoderai/slack-mcp-server@0.0.1",
    "sentry": "@sentry/mcp-server@0.42.0",
    "jira": "mcp-atlassian@0.23.1",
    "fetch": "mcp-server-fetch@2026.10.28",
    "playwright": "@playwright/mcp@0.0.83",
    "filesystem": "@modelcontextprotocol/server-filesystem@1.0.0",
}
"""The package each launcher entry runs. A new version is a change here too, on purpose: it
is code that runs with a connection's secrets."""


# -- the entries -------------------------------------------------------------------------------


def test_every_launcher_entry_runs_an_exact_version():
    launched = [item for item in catalog.CATALOG if item.command is not None]
    assert launched
    for item in launched:
        assert item.command in catalog.LAUNCHERS, item.key
        assert item.requires == item.command, item.key
        args = catalog.expand(item, {k.key: "value" for k in item.config})["args"]
        assert catalog.unpinned_packages(item.command, args) == [], item.key


def test_the_pins_are_the_reviewed_ones():
    packages = {}
    for item in catalog.CATALOG:
        if item.command == "npx":
            assert item.args[0] == "-y", item.key
            packages[item.key] = item.args[1]
        elif item.command == "uvx":
            packages[item.key] = item.args[0]
    assert packages == PINS


def test_hosted_entries_have_nothing_to_pin():
    hosted = [item for item in catalog.CATALOG if item.command is None]
    assert {item.key for item in hosted} == {"github", "linear"}
    for item in hosted:
        assert item.transport == "http" and item.url and not item.args and item.requires is None


def test_a_launcher_entry_may_reach_its_registry():
    for item in catalog.CATALOG:
        if item.command == "npx":
            assert set(catalog.NPM) <= set(item.hosts), item.key
        elif item.command == "uvx":
            assert set(catalog.PYPI) <= set(item.hosts), item.key


# -- what an exact version is ------------------------------------------------------------------

NPX = [
    (["-y", "pkg@1.2.3"], []),
    (["-y", "@scope/pkg@1.2.3", "--flag", "value"], []),
    (["-y", "pkg@1.2.3-beta.1"], []),
    (["--package=pkg@1.2.3", "command"], []),
    (["-p", "pkg@1.2.3", "-p", "other@2.0.0", "command"], []),
    (["./local-server"], []),
    (["-y", "github:owner/repo"], []),
    (["-y", "https://example.com/server.tgz"], []),
    (["-c", "echo hello"], []),
    ([], []),
    (["-y", "pkg"], ["pkg"]),
    (["pkg"], ["pkg"]),
    (["-y", "pkg@latest"], ["pkg@latest"]),
    (["-y", "@scope/pkg"], ["@scope/pkg"]),
    (["-y", "@scope/pkg@next"], ["@scope/pkg@next"]),
    (["-y", "pkg@^1.2.3"], ["pkg@^1.2.3"]),
    (["-y", "pkg@1"], ["pkg@1"]),
    (["-y", "pkg@1.2"], ["pkg@1.2"]),
    (["-y", "pkg@1.x"], ["pkg@1.x"]),
    (["-p", "first", "-p", "second@1.0.0", "command"], ["first"]),
    (["--package", "first", "command@1.0.0"], ["first"]),
    (["-y", "pkg", "other@1.0.0"], ["pkg"]),
]
UVX = [
    (["tool@1.2.3"], []),
    (["tool@1.2.3", "--flag"], []),
    (["--from", "package==1.2.3", "tool"], []),
    (["--from=package==1.2.3", "tool"], []),
    (["--from", "package[extra]==1.2.3", "tool"], []),
    (["--from", "git+https://github.com/owner/repo@0123abc", "tool"], []),
    (["--from", "./checkout", "tool"], []),
    (["--python", "3.12", "tool@1.2.3"], []),
    (["--with", "dependency==1.0", "tool@1.0.0"], []),
    ([], []),
    (["tool"], ["tool"]),
    (["tool", "--flag"], ["tool"]),
    (["tool@latest"], ["tool@latest"]),
    (["--from", "package", "tool"], ["package"]),
    (["--from", "package>=1.0", "tool"], ["package>=1.0"]),
    (["--from", "package~=1.2", "tool@1.0.0"], ["package~=1.2"]),
    (["--python", "3.12", "tool"], ["tool"]),
    (["--with", "dependency", "tool@1.0.0"], ["dependency"]),
    (["--with", "first==1.0,second", "tool@1.0.0"], ["second"]),
    (["-w", "dependency", "tool"], ["tool", "dependency"]),
]


@pytest.mark.parametrize(("args", "unpinned"), NPX, ids=[" ".join(args) or "nothing" for args, _ in NPX])
def test_npx_packages_without_an_exact_version(args, unpinned):
    assert catalog.unpinned_packages("npx", args) == unpinned


@pytest.mark.parametrize(("args", "unpinned"), UVX, ids=[" ".join(args) or "nothing" for args, _ in UVX])
def test_uvx_packages_without_an_exact_version(args, unpinned):
    assert catalog.unpinned_packages("uvx", args) == unpinned


@pytest.mark.parametrize("command", ["node", "python", "docker", "/usr/local/bin/server", None])
def test_other_commands_have_no_registry_package(command):
    assert catalog.unpinned_packages(command, ["server", "tool"]) == []


def test_arguments_that_are_not_strings_are_read_as_written():
    assert catalog.unpinned_packages("npx", ["-y", "pkg", 8080]) == ["pkg"]


# -- the warning a custom connection gets ------------------------------------------------------

UNPINNED = MINIMAL + """\
connections:
  docs: {command: npx, args: [-y, docs-mcp]}
  search: {command: uvx, args: [--from, search-tools, search]}
  both: {command: uvx, args: [--with, helper, lookup]}
"""
PINNED = MINIMAL + """\
connections:
  docs: {command: npx, args: [-y, docs-mcp@1.4.0]}
  search: {command: uvx, args: [--from, search-tools==2.0.1, search]}
  local: {command: node, args: [server.js]}
  web: {url: 'https://mcp.example.com/mcp'}
  files: {catalog: filesystem}
  tickets: {catalog: gitlab, config: {token: t}}
"""
WARNINGS = [
    "connections.docs: runs docs-mcp without an exact version, so each session gets its latest release",
    "connections.search: runs search-tools without an exact version, so each session gets its latest release",
    "connections.both: runs lookup, helper without an exact version, so each session gets its latest release",
]


def version_warnings(warnings: list[str]) -> list[str]:
    return [w for w in warnings if "without an exact version" in w]


def test_a_custom_connection_without_an_exact_version_is_a_warning():
    result = parse_config(UNPINNED)
    assert result.errors == []
    assert version_warnings(result.warnings) == WARNINGS


def test_a_pinned_or_catalog_connection_is_not_warned_about():
    result = parse_config(PINNED)
    assert result.errors == []
    assert version_warnings(result.warnings) == []
