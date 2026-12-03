# Agent environments

The project configuration separates reusable project resources from the environment selected by
an agent. Every configuration uses this schema with `version: 2`.

A project owns resource definitions and agents. An environment selects repositories,
a workstation, service containers and MCP connections, and owns setup commands,
variables, resource limits, caches and the network allowlist. An agent selects exactly
one environment and defines its role, model, provider, runtime and git identity.

## Example

```yaml
version: 2
project:
  slug: example
secret_store: example-secrets

repositories:
  - name: app
    url: https://github.com/example/app.git
    credential: ${secret:GITHUB_TOKEN}

workstations:
  development:
    dockerfile: docker/workstation.Dockerfile
    context: docker
  lightweight:
    image: ubuntu:24.04

services:
  postgres:
    image: postgres:16
    env:
      POSTGRES_USER: app
      POSTGRES_DB: app
      POSTGRES_PASSWORD: ${secret:DB_PASSWORD}
    ports: [5432]
    ready: {command: [pg_isready, -U, app]}
    memory: 512m

connections:
  github:
    catalog: github
    config: {token: "${secret:GITHUB_TOKEN}"}
  reporting:
    url: https://reporting.example.com/mcp
    headers:
      Authorization: "Bearer ${secret:REPORTING_TOKEN}"

environments:
  development:
    repositories: [app]
    workstation: development
    services: [postgres]
    connections: [github]
    setup:
      - cd app && ./scripts/bootstrap.sh
    cache: [~/.cache/uv]
    resources: {memory: 2g}
    env:
      DATABASE_URL: postgres://app:${secret:DB_PASSWORD}@postgres:5432/app
    network:
      allow: [pypi.org, '*.pythonhosted.org']
  review:
    repositories: [app]
    workstation: lightweight
    connections: [github]
  analytics:
    connections: [reporting]
  minimal: {}

agents:
  developer:
    environment: development
    role: Implement changes and run the relevant checks.
  reviewer:
    environment: review
    role: Review changes and report actionable findings.
  analyst:
    environment: analytics
    role: Use reporting tools to investigate and explain the requested data.
  coordinator:
    environment: minimal
    role: Analyze the supplied context and report the result.
```

The example repository and MCP endpoints are placeholders. The workstation Dockerfile
and setup commands must exist in the corresponding repositories.

## Selection and defaults

- `repositories` remains a list of named repository definitions. `workstations`,
  `services` and `connections` are catalogs keyed by name. A repository's `credential`
  serves fetches and pushes alike; there is no `push` setting (removed 2026-12-03,
  config-repo.md §2), so an environment that must not push selects a repository
  definition whose credential is read-only.
- Each environment's `repositories`, `services` and `connections` are ordered lists of
  catalog names. Omitted lists and `[]` both select nothing. Duplicate or missing
  references are errors.
- `workstation` is an optional name from `workstations`. Omission uses the install's
  default workstation image. A catalog workstation contains `image` or `dockerfile`
  and optional `context`; `setup` and `cache` belong to the environment.
- `setup`, `cache`, `env`, `resources` and `network` live
  inside an environment. Root `workstation`, `resources`, `env` and `network` are refused.
  There is no environment inheritance or agent override.
- Every agent must name an environment. `agents.<name>.connections` is refused in
  the project schema; select connections in the environment instead.
- `notes` remains shared project guidance. Model, provider, runtime, role and identity
  remain agent settings.
- Repository folder/service name and service port conflicts are checked within each
  selected environment. Two services in different environments may use the same port.
- A tools-only environment still runs the agent runtime in a workstation. Empty MCP
  connections do not disable the runtime's built-in tools, including shell/file tools.
- Selecting resources does not grant access to another project's secret store or bypass
  installation network restrictions. HTTP and stdio MCP connections retain their existing
  behavior. Application dependencies still use normal client connections: an external
  TCP service needs separate infrastructure network permission; this change does not add it.

## Execution, secrets and persistence

Before building images or reading secret values, the worker resolves the chosen
configuration into one execution plan. Only selected repositories, services, workstation,
connections and environment settings are present. That plan, with secret references,
is stored on the run with the config commit and environment name. The runner and egress
policy consume it; subsequent config changes do not expand the active run's access.

Task intake and preparation check only the chosen environment's required secret keys.
Missing keys for another environment do not block that task. The Config page still
reports all keys referenced by the file so administrators can provision every environment.
Secrets are not included in environment descriptions or diagnostic snapshots as values.

Services belong to each run, not to the environment definition. Two simultaneous runs
of the same environment get independent service containers. Services have no persistent
data volume. Caches persist per project **and environment**; different environments do
not share cache directories even when their container paths match. Runs of the same
environment retain the existing shared-cache behavior.

## Verify and inspection

Verify reads one config commit, then checks each environment in file order, including
unassigned environments. Each gets a separate Run, its selected images and services,
setup commands and MCP tool listing. Steps carry the environment name. A missing secret
or failed setup in one environment does not prevent the other environments from being
checked; the overall verification fails if any environment fails.

The active verification plan is pinned in the database. Its runner and egress policy do
not follow a later project snapshot. MCP tool inventories are stored separately per
environment, because a stdio connection can expose different tools in different images.
The panel shows environment selections and the environment recorded by each task.

The local skill check validates every environment with `--validate`. For a Docker check,
select one with `--environment NAME` (optional if the file has only one environment):

```sh
bash skill/skills/exradius-project/scripts/check.sh --validate /path/to/config
bash skill/skills/exradius-project/scripts/check.sh --environment development /path/to/config
```

Run that check for each environment that should be exercised locally. The read-only
describe command shows each environment, or the selected agent's environment with
`--agent NAME`.

## Execution plans

The backend stores the selected environment as a separate execution plan on each run
and verification. The operator Run contract receives only those selected resources.
