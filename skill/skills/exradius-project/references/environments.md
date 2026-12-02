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
    push: true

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
  `services` and `connections` are catalogs keyed by name.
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

## Local validation

Use `scripts/check.sh --validate <config>` to validate all environments; it prints a
line per environment with its agents, what it selects, the keys it requires and the
hosts its agents may reach. For a Docker check, use
`scripts/check.sh --environment NAME <config>` and repeat for each environment; pass
`--repo` only for the repositories that environment selects. When the file has only one
environment, the selector is optional. Local caches are also separated by environment:
`~/.cache/exradius-check/<slug>/environments/<name>/`.
