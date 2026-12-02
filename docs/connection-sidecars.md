# Connections that bring their own container

Status: proposed design, 2026-11-12. Not implemented. Companion to `config-repo.md` §5
(the catalog) and `kubernetes.md` §5, §7.4, §13 (the Run resource, sidecars, Verify).
§8 lists what was seen live and what was not.

## 1. Why

A connection a project adds must work. Today a catalog entry that is a program
(`playwright`, `gitlab`, `fetch`, ...) is started inside the project's workstation, so it
needs things the workstation may not have. The `playwright` entry needs the most:

- `npx`, which the default workstation image lacks;
- Chromium's system libraries, which need root and therefore the project's Dockerfile;
- the browser itself, a download the agent phase is refused (it is redirected to
  `storage.googleapis.com`, a host anyone can keep files on), so a setup command.

A project that writes `catalog: playwright` and nothing else passes Verify, because
listing tools starts no browser, and then every `browser_*` call fails in a task (UI-101,
§8). The rule this design follows: **what a connection needs comes with the connection,
not with the project.**

## 2. The model

A catalog entry may name a **sidecar**: an image that holds the MCP server and all it
needs, which Exradius runs as one more container of the run's pod. The agent reaches it
over HTTP on the pod's `localhost`.

```yaml
connections:
  playwright:
    catalog: playwright      # nothing else: no image, no setup line, no network.allow
agents:
  developer:
    connections: [playwright]
```

- The workstation needs nothing for it, so it can be the default image.
- The server and its browser are one pinned image, so their versions always match.
- The mechanism is the one `services` already use (`kubernetes.md` §7.4): a native
  sidecar on the pod's `localhost`, with the proxy variables, under the run's
  NetworkPolicy. The differences from a service are in §4.

Only the connections of the run's agent get a container. A project that lists
`playwright` for one agent pays for the browser only in that agent's runs.

## 3. The catalog entry

`CatalogEntry` gains an optional `sidecar`:

| Field | Meaning | `playwright` |
|---|---|---|
| `image` | Reference with a version tag and a digest | `mcr.microsoft.com/playwright/mcp:v0.0.85@sha256:cc70a692...` (Microsoft's image, decided 2026-11-12) |
| `args` | Appended to the image's entrypoint; config keys with target `arg` follow | `--port 8931` |
| `port` | Where the server listens on `localhost` | `8931` |
| `path` | The MCP endpoint | `/mcp` |
| `ready` | An exec check in the container (the server binds `127.0.0.1`, which a `tcpSocket` probe cannot reach) | a one-line `node` connect to the port |
| `memory` | The container's memory request; no limit | `512Mi` |

For such an entry:

- `transport` is `http` and `expand` gives `url: http://localhost:<port><path>`. The
  runner needs no change: it already speaks HTTP to a connection, and `localhost` is in the
  workstation's `NO_PROXY`.
- `requires` is empty (no launcher warning) and `hosts` is empty (nothing is downloaded in
  the agent phase).
- The image's entrypoint already carries `--headless --browser chromium --no-sandbox`.
  The container is the browser's sandbox.

Validation, in `schemas/project_config.py` and the skill's copy:

- a project service that declares the sidecar's port is an error naming both;
- an agent that lists two connections of the same sidecar entry is an error (one port).

## 4. In the pod

The Run spec gains `spec.connections`, a list the worker fills from the agent's sidecar
connections: `name`, `image`, `args`, `ready`, `memory`. The operator turns each into a
container `connection-<name>`, a native sidecar after the services and before `setup-*`.
A separate list, not more flags on `ServiceSpec`, because it differs from a service in
every line below.

| | Service (`service-<name>`) | Connection (`connection-<name>`) |
|---|---|---|
| Who chose the image | the project | Exradius's catalog |
| User | the image's own | the run uid and gid, `runAsNonRoot` |
| Capabilities | drop `ALL`, add six | drop `ALL`, add none |
| Mounts | none | the workspace's `work` at `/work`, read-write; working directory `/work` |
| Host name | its name, by `hostAliases` | none: the agent has the tools, not an address |
| Environment section | listed | not listed |
| Step | "Start service <name>" | "Start connection <name>" |

- **`/work` is shared** so that a file the agent names in a tool call is the same file on
  both sides: a screenshot saved as `before.png` can be attached to the result, and a file
  under `/work` can be uploaded to a page. The server resolves names against the client's
  root, which is `/work`. Without the mount a named screenshot fails (UI-104, §8).
- The container does not get the home, `/tmp`, the state directory, the runtime bundle,
  the run token or any Secret key. Its root filesystem is writable, as a service's is (the
  browser writes a profile and a cache).
- **Network.** It gets the workstation's proxy variables, and Chromium honours them, so
  the browser is held to the agent phase's allowlist like every process of the pod. It
  opens the app the agent started on `localhost:<port>` directly. No other pod reaches the
  server: run pods accept no ingress.
- **Lifecycle** is a service's: started before setup, restarted if it crashes, kept while
  the run waits for an answer, stopped when the workstation ends.
- User namespaces and `runs.runtimeClassName` apply to it as to every container of the pod.

## 5. Verify

- "Start connection <name>" is a step of the verify Run like "Start service <name>", with
  the same 120 s deadline. An image that cannot be pulled is the install's problem, not
  the project's: `diagnose.py` says so and names the value in §6.
- "List tools <name>" is unchanged; it now talks to the sidecar.
- Verify still starts no browser. It does not need to: the image is the catalog's, the
  same for every project, so a browser that cannot start is an Exradius defect and belongs
  to Exradius's own end-to-end check (`deploy/kind/e2e.py` gains a task that takes a
  screenshot), not to each project's Verify.

## 6. The install

- The image is Microsoft's, pinned by tag and digest in the catalog and updated with an
  Exradius release (decided 2026-11-12). An Exradius-built image was the alternative: it
  would keep every image of an install in `images.registry`, at the price of a build to
  maintain.
- `catalog.images.<entry>` in the chart's values replaces an entry's image, for a cluster
  that pulls only from its own registry. Empty means the catalog's reference.
- Nodes pull the image, not the egress proxy: `runs.imagePullSecrets` applies.
- The Playwright image is about 1.5 GB unpacked. The first run on a node waits for the
  pull; later runs do not (`IfNotPresent`).

## 7. What changes where

One commit for the contract (`kubernetes.md` §5: the Run spec, `worker/run_objects.py` and
the CRD move together):

1. **Operator.** `ConnectionSpec` and `spec.connections` in `api/v1alpha1`; the container
   in `internal/podspec` (golden files); "Start connection" in the step mapping; the CRD
   regenerated into the chart.
2. **Backend.** `catalog.Sidecar` and the `playwright` entry; `expand`; the two validation
   rules; `run_objects.py` writes `spec.connections`; the step name in `verify.py`; the
   pull diagnosis; a setting for the image overrides.
3. **Chart.** `catalog.images`, passed to the worker.
4. **Skill.** The catalog copy in `exradius_check.py` gains the sidecar fields, and the
   local check starts the image next to the services so `--list-tools` and `--run` see it.
   `pitfalls.md` loses "The Playwright connection has no browser"; `schema.md` says the
   entry runs in its own container. `test_skill_check.py` compares the new fields.
5. **Docs.** `config-repo.md` §5, `kubernetes.md` §5, §7.4, §13 and §16, `CLAUDE.md`.

It replaces the entry as it is today (`npx -y @playwright/mcp@latest --headless --browser
chromium`, with the libraries in the project's Dockerfile and `install-browser` in setup),
which works (UI-103) but asks the project for both.

Accepted when a project with the **default workstation image** and `catalog: playwright`
alone runs a task whose agent saves a screenshot under `/work` by name and attaches it.

## 8. Checked on 2026-11-12, and not

On kind (arm64), project `ui-check`, model `claude-sonnet-5-5`:

| Task | Setup | Outcome |
|---|---|---|
| UI-101 | the catalog entry as it was, libraries in the image | No browser: `Chromium distribution 'chrome' is not found at /opt/google/chrome/chrome`, then the download refused (`storage.googleapis.com`). Verify had passed. |
| UI-102 | server and browser installed by setup, custom command with `--browser chromium` | Screenshots taken, read and attached. 59 s. |
| UI-103 | the corrected entry's command, `install-browser chromium` in setup | The same. The agent phase reached only the model and npm. |
| UI-104 | this design with today's features: the image as a `service`, `url: http://localhost:8931/mcp`, a workstation with nothing of a browser | The same, 51 s; the agent phase reached only the model. |

Also seen:

- The image `mcr.microsoft.com/playwright/mcp` exists for `amd64` and `arm64`, runs as
  uid 1000, and has version tags (`v0.0.85`).
- In UI-104 Chromium's own request to `content-autofill.googleapis.com` was refused by the
  egress proxy: the sidecar's browser goes through the proxy.
- Over HTTP a screenshot without a file name comes back as an image; one with a name is
  written to disk and comes back as a path only.
- In UI-104 a named screenshot failed with `EACCES: permission denied, mkdir '/work'`
  (services mount nothing). The agent attached its screenshots by copying the blobs Claude
  Code had stored under the state directory, which is not a path to rely on.

Not checked:

- the container with `/work` mounted, the run uid and no capabilities (§4 as written);
- the server bound to `127.0.0.1` with an exec check (UI-104 used `--host 0.0.0.0` and a
  `tcp` check);
- file upload from `/work`;
- `amd64`, and gVisor (Chromium with `--no-sandbox` under `runsc`);
- an application behind a login, and anything larger than a static page;
- the image's memory use under a real page.

## 9. Open, and later

- **The other program entries** (`gitlab`, `slack`, `sentry`, `filesystem` with `npx`;
  `postgres`, `jira`, `fetch` with `uvx`) break the rule of §1 the same way on the default
  image. They can move to sidecars one by one, but each needs an image that serves it over
  HTTP, and `filesystem` needs `/work`. Not part of this change.
- **Pre-pulling** the image on run nodes (`nodeSetup`) when the first-run wait matters.
- **Mobile.** Nothing here shows a native screen. An Android emulator needs KVM, which a
  run pod does not have, and an iOS simulator needs macOS.
