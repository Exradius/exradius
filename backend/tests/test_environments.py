"""Environment selection is shared by preparation, secrets, networking and MCP tools."""

import pytest
import yaml

from exradius.network import allowed_hosts
from exradius.schemas.project_config import parse_config
from exradius.worker.builds import build_jobs


CONFIG = """\
version: 2
project: {slug: example}
secret_store: team
repositories:
  - name: app
    url: https://github.com/example/app.git
    credential: ${secret:GIT_TOKEN}
workstations:
  development:
    dockerfile: docker/Dockerfile
services:
  db:
    image: postgres:16
    ports: [5432]
    env: {POSTGRES_PASSWORD: "${secret:DB_PASSWORD}"}
connections:
  reporting:
    url: https://reports.example.com/mcp
    headers: {Authorization: "Bearer ${secret:REPORTING_TOKEN}"}
environments:
  development:
    repositories: [app]
    workstation: development
    services: [db]
    connections: []
    setup: [./bootstrap.sh]
    cache: [~/.cache/uv]
    resources: {memory: 2g}
    env: {DATABASE_URL: "postgres://app:${secret:DB_PASSWORD}@db/app"}
    network: {allow: [pypi.org]}
  analytics:
    connections: [reporting]
  empty: {}
agents:
  developer: {environment: development}
  analyst: {environment: analytics}
  reviewer: {environment: empty}
"""


def test_each_agent_gets_only_its_environment():
    result = parse_config(CONFIG, config_dir=".exradius")
    assert result.errors == []
    config = result.config
    developer = config.for_agent("developer")
    assert [repo.name for repo in developer.repositories] == ["app"]
    assert list(developer.services) == ["db"]
    assert developer.workstation.dockerfile == ".exradius/docker/Dockerfile"
    assert developer.workstation.setup == ["./bootstrap.sh"]
    assert developer.workstation.cache == ["~/.cache/uv"]
    assert developer.resources.memory == "2g"
    assert developer.secret_names() == ["DB_PASSWORD", "GIT_TOKEN"]
    assert len(build_jobs(developer)) == 1
    analyst = config.for_agent("analyst")
    assert analyst.repositories == [] and analyst.services == {}
    assert analyst.workstation.setup == [] and build_jobs(analyst) == []
    assert analyst.secret_names() == ["REPORTING_TOKEN"]
    assert analyst.connection_names("analyst") == ["reporting"]
    assert allowed_hosts(config, "analyst") == []
    assert allowed_hosts(config, "developer") == ["pypi.org"]
    assert config.for_agent("reviewer").secret_names() == []
    assert len(config.repositories) == 1 and len(config.connections) == 1


@pytest.mark.parametrize(("edit", "message"), [
    (lambda c: c["agents"]["analyst"].update(connections=[]), "connections: unknown key"),
    (lambda c: c["agents"]["analyst"].update(environment="missing"), "no environment named 'missing'"),
    (lambda c: c["environments"]["analytics"].update(services=["missing"]), "no service named 'missing'"),
    (lambda c: c["environments"]["analytics"].update(connections=["reporting", "reporting"]), "is listed twice"),
    (lambda c: c.update(env={}), "env: unknown key"),
])
def test_invalid_environment_references_and_overrides_are_rejected(edit, message):
    raw = yaml.safe_load(CONFIG)
    edit(raw)
    result = parse_config(yaml.safe_dump(raw))
    assert result.config is None
    assert any(message in error for error in result.errors), result.errors


def test_service_ports_only_conflict_when_selected_together():
    raw = yaml.safe_load(CONFIG)
    raw["services"]["other-db"] = {"image": "postgres:16", "ports": [5432]}
    assert parse_config(yaml.safe_dump(raw)).errors == []
    raw["environments"]["development"]["services"].append("other-db")
    result = parse_config(yaml.safe_dump(raw))
    assert any("environments.development" in e and "5432" in e for e in result.errors)


def test_previous_project_wide_configuration_is_not_supported():
    result = parse_config("version: 1\nproject: {slug: old}\nagents: {dev: {}}\n")
    assert result.config is None


def test_execution_plan_is_not_a_project_configuration():
    config = parse_config(CONFIG).config
    plan = config.for_agent("analyst")
    assert "version" not in plan.model_dump()
    assert "environments" not in plan.model_dump()
    assert plan.environment_name == "analytics"


def test_environment_caches_are_isolated_and_fit_the_run_contract():
    import re
    from exradius.worker.run_objects import _workstation

    raw = yaml.safe_load(CONFIG)
    raw["environments"]["analytics"]["cache"] = ["~/.cache/uv"]
    config = parse_config(yaml.safe_dump(raw)).config
    first = _workstation(config.for_agent("developer"), "image", [])["caches"][0]
    second = _workstation(config.for_agent("analyst"), "image", [])["caches"][0]
    assert first["path"] == second["path"] == "/home/runner/.cache/uv"
    assert first["name"] != second["name"]
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", first["name"])
