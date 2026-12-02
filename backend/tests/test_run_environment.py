"""docs/run-environment.md on Kubernetes: declared memory, caches and commands in the config
(docs/kubernetes.md §6, §7.6), all of which run since phase 3."""

from __future__ import annotations

import uuid

import pytest

from exradius import capabilities
from exradius.config_repo import read_snapshot
from exradius.models import Run
from exradius.schemas.project_config import format_memory, memory_bytes, parse_config
from exradius.worker import caches
from exradius.worker.run_objects import quantity
from tests.config_factory import compose_config
from tests.conftest import BASE_CONFIG, make_config_repo
from tests.test_api import admin, client, control, make_run, setup_configuration, sync_db  # noqa: F401

GiB = 1024**3
MINIMAL = """\
version: 2
project: {slug: p}
agents:
  a: {environment: a}
environments:
  a:
    connections: []
"""

DECLARED = compose_config(BASE_CONFIG, """\
resources:
  memory: 6g
workstation:
  setup: [pnpm install]
  cache:
    - ~/.local/share/pnpm/store
    - /var/cache/apt-lists
services:
  minio:
    image: minio/minio
    command: [server, /data]
    memory: 512m
""")


def errors(text: str) -> list[str]:
    result = parse_config(text)
    assert result.config is None
    return result.errors


# The config ---------------------------------------------------------------------------------


def test_resources_cache_and_command_parse():
    config = parse_config(DECLARED).config.for_agent("bug-fixer")
    assert config.resources.memory == "6g" and config.workstation_memory == 6 * GiB
    assert config.services["minio"].command == ["server", "/data"] and config.services["minio"].memory == "512m"
    assert config.workstation.cache == ["~/.local/share/pnpm/store", "/var/cache/apt-lists"]
    plain = parse_config(MINIMAL).config.for_agent("a")
    assert plain.resources.memory is None and plain.workstation_memory is None and plain.workstation.cache == []


def test_memory_sizes():
    assert memory_bytes("512m") == 512 * 1024**2 and memory_bytes("1.5G") == int(1.5 * GiB)
    assert format_memory(6 * GiB) == "6g" and format_memory(1536 * 1024**2) == "1.5g"
    assert format_memory(512 * 1024**2) == "512m"
    for value, message in (("6", "must be a size with a unit"), ("6gb", "must be a size with a unit"),
                           ("1k", "must be at least 6m"), ("lots", "must be a size with a unit")):
        assert errors(compose_config(MINIMAL, f"resources: {{memory: {value}}}\n")) == [f"environments.a.resources.memory: {message}, such as 512m or 6g"
                                                                         if "unit" in message else f"environments.a.resources.memory: {message}"]
    assert errors(compose_config(MINIMAL, "resources: {cpu: 2}\n")) == ["environments.a.resources.cpu: unknown key"]
    assert errors(compose_config(MINIMAL, "services:\n  db: {image: postgres, memory: 512}\n")) == [
        "services.db.memory: must be a size with a unit, such as 512m or 6g"]


@pytest.mark.parametrize("entry,message", [
    ("cache", "must start with ~/ (the home directory) or / (an absolute path)"),
    ("~", "must start with ~/ (the home directory) or / (an absolute path)"),
    ("~/", "must name a directory below ~ or /, not the home or the root itself"),
    ("/work/node_modules", "must be outside /work"),
    ("/work", "must be outside /work"),
    ("/exradius/state/x", "/exradius is reserved"),
    ("/etc/passwd", "/etc/passwd is reserved"),
    ("~/../etc", "must not use '..'"),
    ("/tmp", "must name a directory below /tmp, not /tmp itself"),
])
def test_cache_paths_are_checked(entry, message):
    assert errors(compose_config(MINIMAL, f"workstation:\n  cache: ['{entry}']\n")) == [f"environments.a.cache[0]: {message}"]


def test_cache_entries_are_unique_and_commands_not_empty():
    assert errors(compose_config(MINIMAL, "workstation:\n  cache: [~/.m2, ~/.m2/]\n")) == ["environments.a.cache[1]: '~/.m2/' is listed twice"]
    assert errors(compose_config(MINIMAL, "workstation:\n  cache: [~/.m2, /home/runner/.m2]\n")) == [
        "environments.a.cache[1]: '/home/runner/.m2' is listed twice"]
    assert errors(compose_config(MINIMAL, "services:\n  r: {image: redis, command: [redis-server, --port, 6380]}\n")) == [
        "services.r.command[2]: must be a string"]
    config = parse_config(compose_config(MINIMAL, "services:\n  r: {image: valkey, command: [valkey-server, --save, '']}\n")).config
    assert config.services["r"].command == ["valkey-server", "--save", ""]
    assert errors(compose_config(MINIMAL, "services:\n  db: {image: postgres, command: []}\n")) == [
        "services.db.command: List should have at least 1 item after validation, not 0"]


# Caches: path naming (the operator mounts them from the project volume) ----------------------------


def test_cache_paths_and_names():
    assert caches.target_path("~/.local/share/pnpm/store/", "/home/runner") == "/home/runner/.local/share/pnpm/store"
    assert caches.target_path("/var/cache/apt-lists", "/home/runner") == "/var/cache/apt-lists"
    assert caches.sanitise("~/.local/share/pnpm/store") == "local_share_pnpm_store"
    assert caches.sanitise("/var/cache/apt-lists") == "var_cache_apt-lists"
    assert caches.sanitise("~/...") == "cache"
    assert caches.cache_specs(["~/.cache/uv", "/cache/uv/"]) == [
        {"path": "/home/runner/.cache/uv", "name": "0-cache_uv"},
        {"path": "/cache/uv", "name": "1-cache_uv"},  # the index keeps equal names apart
    ]


def test_caches_and_services_are_runnable_without_warnings(tmp_path):
    remote = make_config_repo(tmp_path / "repos", {"exradius.yaml": DECLARED})
    snapshot = read_snapshot(tmp_path / "cache", uuid.uuid4(), str(remote))
    assert snapshot.config is not None and snapshot.errors == [] and snapshot.warnings == []
    assert capabilities.unsupported(snapshot.config) == [] and capabilities.warnings(snapshot.config) == []
    built = parse_config(compose_config(MINIMAL, "services:\n  db: {dockerfile: Dockerfile}\n"),
                         lookup=lambda path: "tree" if path in ("", ".") else "blob").config
    assert capabilities.unsupported(built) == [] and capabilities.unsupported(None) == []


def test_a_project_with_services_is_runnable(admin, tmp_path):
    project = setup_configuration(admin, tmp_path, compose_config(BASE_CONFIG, "services:\n  db: {image: 'postgres:16'}\n"))["project"]
    assert project["runnable"] is True and project["health"] == "ok" and project["errors"] == []
    assert "cache_bytes" not in project  # no Exradius process mounts the caches any more


def test_declared_memory_becomes_a_quantity():
    assert quantity("6g") == "6Gi" and quantity("512m") == "512Mi" and quantity("1.5g") == "1536Mi"
    assert quantity("6m") == "6Mi"


def test_task_rows_say_waiting_for_cluster_capacity(admin, sync_db, tmp_path):
    task_id, run_id = make_run(admin, sync_db, tmp_path, state="preparing", with_token=None)
    sync_db.execute(Run.__table__.update().where(Run.id == uuid.UUID(run_id)).values(waiting_for="capacity"))
    sync_db.commit()
    [row] = admin.get("/api/tasks").json()
    assert row["waiting_for"] == "capacity" and row["state"] == "preparing"
    detail = admin.get(f"/api/tasks/{task_id}").json()
    assert detail["waiting_for"] == "capacity" and detail["run"]["waiting_for"] == "capacity"
