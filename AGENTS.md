# Repository Guidelines

## Project Structure & Module Organization

- `backend/exradius/`: Python API, worker, runner, and schemas; tests in `backend/tests/`.
- `operator/`, `egress/`, `builder/`: Go Kubernetes operator, egress proxy, and build credential helper; tests alongside source.
- `frontend/src/`: React/TypeScript admin panel; static assets in `frontend/public/`.
- `bridges/`: shared bridge kit, GitHub/Jira integrations, and Desk; each Python package has `tests/`; Desk's frontend is `bridges/desk/web/`.
- `charts/exradius/` and `deploy/`: Helm, Docker, kind, and Terraform configuration.
- `skill/`: Claude Code plugin; `docs/`: design notes and media.

## Build, Test, and Development Commands

Run commands from the repository root unless a directory change is shown. Use Python 3.14+, uv, Node 24, and the Go version in `go.work`.

- `cd backend && uv sync && uv run pytest`: install dependencies and run backend tests.
- `cd bridges/kit && uv run pytest`: test the kit; repeat in the changed bridge directory.
- `make -C operator test`: run Go tests and Kubernetes envtest. Use `make -C egress test` or `make -C builder test` for race-enabled tests; each supports `build`.
- `cd frontend && npm install && npm run dev`: start Vite on port 5173.
- In `frontend/` or `bridges/desk/web/`, run `npm run lint`, `npm test`, and `npm run build` for ESLint, Vitest, and TypeScript/Vite compilation.
- `make -C deploy/kind dev-up`, then `tilt up`: start the local stack. `make -C deploy/kind e2e PROJECT=<slug>` exercises a configured project.

## Coding Style & Naming Conventions

Use four-space Python indentation and `snake_case`; two-space TypeScript indentation, PascalCase components, camelCase functions, double quotes, and semicolons. Format Go with `go fmt`. Follow neighboring code; no backend linter is configured.

## Testing Guidelines

Use pytest/pytest-asyncio (`test_*.py`), Go (`*_test.go`), and Vitest/Testing Library (`*.test.ts(x)`). Add regression coverage for changed behavior; no numeric coverage threshold is configured. Reuse backend SQLite, FakeCluster, and local bare-repository fixtures. Broker integration tests require `EXRADIUS_TEST_BROKER_URL` (kit: `EXRADIUS_KIT_TEST_BROKER_URL`).

## Commit & Pull Request Guidelines

Follow history's imperative subjects without scope prefixes, e.g., “Add a public cancel message.” Keep changes focused. PRs should describe behavior, link relevant issues, list validation, and include screenshots for UI changes.

## Architecture & Security

Keep bridges on public contracts without backend imports. Update Go API types, Python consumers, and generated CRDs together (`make -C operator generate manifests`). Synchronize config-schema changes with the skill validator. Never log or return secret values.
