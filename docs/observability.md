# Observability

Status: proposed 2026-11-12, not agreed and not built. §4 follows a decision of the same day:
cost is computed from recorded requests and prices, not estimated. Companion to
`architecture.md` §4.3 and §5 and `kubernetes.md` §8, §9, §11 and §15. Internal design note.

## 1. Why

"What happened to this task, how long did each part take, and what did it cost?" has no full
answer today. Most of the data exists for a moment and is then dropped:

| Question | Today | Where it goes |
|---|---|---|
| Which state, when | `events` rows, the task page's Timeline | kept |
| What happened inside `preparing` | nothing recorded for config read, build wait, capacity wait | never recorded |
| How long each clone, service and setup command took, and what it printed | the operator writes every step into the Run's status (times, exit code, last 4000 characters of its log) | lost when the Run is deleted at finalize; only a failed step's tail survives, inside `runs.error` |
| What a service printed while the agent worked | the pod's log | lost with the pod |
| Tokens and cost | the Agent SDK's result message is one line of the transcript; the transcript viewer shows it | not a column, not in `task.result`, not summed anywhere |
| How the system is doing | controller-runtime metrics on the operator | nothing scrapes them; api, worker and egress proxy have none |
| What a process did for one task | plain-text lines on stdout, about 65 log calls in the backend, no task or run id in them | wherever the installer sends pod logs, if anywhere |

Verify already keeps its steps (`project_verifications.steps`). Task runs, which matter more,
do not.

## 2. Principles

- **Postgres answers for a task.** Everything the task page shows comes from Postgres and the
  object store. An install with no log or metrics system still shows the whole journey.
- **Record what already exists first.** The Run's status holds a run's steps, and every
  model response states its own usage as it passes the egress proxy. Phases A and B mostly
  stop throwing those away.
- **A cost is exact or it is flagged.** A request is priced from the provider's own counts
  and a stored price, or it is shown as not priced. No figure is ever an estimate (§4.5).
- **Exradius emits, the installer collects.** No log database and no metrics database ship
  with Exradius. Processes write JSON lines to stdout and serve `/metrics`; Loki, CloudWatch,
  Cloud Logging, Azure Monitor or Prometheus are the installer's choice (`kubernetes.md` §15).
- **Measure, do not limit.** No budgets, no caps, no alerts that stop a run: the decision of
  2026-11-05 (no run limits) stands. Usage is reported, nothing acts on it.
- **Nothing here may break a run.** A span, a usage report or a log upload that fails is
  logged and dropped, as a transcript event is today.

## 3. The journey: spans

A **span** is one named piece of a run with a start and an end. States stay what they are
(`events`); spans are what happened inside them.

### 3.1 The table

`run_spans` (migration `0009`):

| Column | |
|---|---|
| `run_id` | the run; rows go with it |
| `key` | unique per run, so every write is an upsert: `config`, `build:workstation`, `pod:1`, `step:1:clone-0`, `session:2`, `delivery` |
| `kind` | `config`, `build`, `attachments`, `pod`, `step`, `service`, `egress`, `session`, `delivery` |
| `name` | what the panel shows. Steps keep the name the operator gives them in Run status, which Verify shows too: "Prepare workspace", "Clone api (main)", "Start service db", "Setup: uv sync". The worker's own follow Verify's wording: "Read config", "Build workstation" |
| `state` | `running`, `passed`, `failed`, `cancelled` |
| `started_at`, `ended_at` | |
| `detail` | JSON: exit code, reason, node, image, build id, turns, whatever the kind has |
| `log` | the step's log tail, when it has one |

A span still `running` when the run is finalized is closed with the run's end time and
`cancelled`.

### 3.2 Who writes which span

| Span | Start, end | Writer |
|---|---|---|
| `config` | around `read_run_config` (detail: the commit) | worker |
| `build:<job>` | around the wait for each Build; `detail.cached` when the image already existed and nothing was waited for | worker |
| `attachments` | around the URL downloads, only when the task has any | worker |
| `pod:<generation>` "Start pod" | from the Run's creation (or the generation bump) to the first container that started. Covers scheduling, volume attach and image pulls: the kubelet does not report them apart. Detail: node, the scheduler's message while unschedulable, pull failures | worker, from Run status |
| `step:<generation>:<container>` | the operator's `status.steps`: prepare, each clone, each service, each setup command, with exit code, reason and log tail | worker, from Run status |
| `egress` | the runner's wait until every proxy pod sees the agent phase | runner |
| `session:<n>` | one SDK call: the start, then one per resume. Detail: session id, turns, API time, result subtype, stop reason, the API's error status, `stopped_for: question` when it was interrupted for one | runner |
| `delivery` | the delivery check | runner |

Waiting for an answer is not a span: `info_requests` already has `created_at`, `answered_at`
and `delivered_at`, and the journey reads them.

- **Worker spans** are written in short transactions of their own from `execute` and
  `_launch`.
- **Run status is mirrored in `_settle`**, which already receives every status change of the
  Run, and once more in `finalize` before the Run is deleted, for the paths that end a run
  without a last settle (cancel, a pod the operator failed). Only steps whose state or end
  time changed are written.
- **Runner spans** go through a new `POST /internal/runs/{id}/spans` (the run's token, as
  every internal route). The body is a list of `{key, kind, name, state, started_at,
  ended_at, detail}`.
- A pod recreated while the run waited (`kubernetes.md` §8.3) gets a new generation, so its
  second "Start pod" and its repeated setup steps show as their own rows.

### 3.3 Reading it

- `GET /api/tasks/{task_id}` gains `spans` (without `log`).
  `GET /api/tasks/{task_id}/spans/{key}/log` returns one tail.
- **Task page.** The Timeline card becomes the journey: the states as today, and under each
  state the spans that ran in it, each with its duration and a bar scaled to the run. A row
  opens to its detail and log tail. Failed rows are open from the start. While the task is
  live the spans are refetched, the way the Network tab is.
- **Tasks list.** A duration column (received to ended).

## 4. Usage and cost

Decided 2026-11-12: cost is computed, not estimated. Exradius records every model request
with the usage the provider reported for it, holds the price of each model, and multiplies.

### 4.1 Why not the Agent SDK's figures

The SDK's result message carries `total_cost_usd` and `model_usage`. Checked against its cost
page (`code.claude.com/docs/en/agent-sdk/cost-tracking`) and the pinned versions (Agent SDK
0.2.178, Claude Code 2.1.318), they cannot give an exact cost:

- The dollar figures are Claude Code's estimate from a price table built into it. Its own
  documentation calls them "not authoritative billing data".
- `model_usage` is a total per model. Prices are per request (§4.2): a total cannot tell a
  request over a prompt-length threshold from one under it.
- It has one number for cache writes. The 5-minute and the 1-hour cache are priced apart.
- A runner killed mid-call (memory limit, node loss) reports nothing. The requests were
  still billed.
- A resumed call reports the session's whole spend since Claude Code 2.1.277 and only its
  own before; a crashed session may report zeroes.

They stay in the transcript, where they are a useful second opinion (§9.1).

### 4.2 What a request's price depends on

Checked on 2026-11-12 against the pricing page and the Messages API reference. Everything
below is in the `usage` object of each response.

| Depends on | Field | Rule |
|---|---|---|
| Model | `model` | Five prices per million tokens: input, 5-minute cache write, 1-hour cache write, cache read, output. Cache read is not a fixed share of input (0.025× to 0.1× by model), so all five are stored |
| Tokens | `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation.ephemeral_5m_input_tokens`, `cache_creation.ephemeral_1h_input_tokens` | each times its price |
| Prompt length | input + cache read + cache write of the request | Claude Haiku 5.5: a request over 100,000 pays higher prices on all five. Decided per request |
| Speed | `speed` | `fast` has its own prices |
| Geography | `inference_geo` | `us` multiplies every token price by 1.1 |
| Service tier | `service_tier` | `standard` is the list price. `priority` is capacity bought ahead under a contract and `batch` is not used by Claude Code: neither is priced here, both are flagged (§4.5) |
| Web search | `server_tool_use.web_search_requests` | $10 per 1,000. Web fetch is free |

Volume discounts, private offers, credits and tax are not properties of a request. They are
outside Exradius.

### 4.3 Recording: the egress proxy

Every model request of a run goes through the proxy's `/anthropic` route
(`kubernetes.md` §11), subagents and Claude Code's own helper requests included. The proxy
already writes a record per request (status, bytes, duration). For a successful
`POST …/v1/messages` it now reads the usage too.

- **How.** The response is copied as it passes; it is never buffered or changed. From a
  stream the proxy takes `message_start` (the model and the first usage, with the cache
  split, tier, geography and speed) and the last `message_delta` (the cumulative counts and
  `server_tool_use`). From a plain JSON response it takes `usage`. On this route the proxy
  does not forward the client's `Accept-Encoding`, so the transport decodes the body itself.
  Standard library only, as the rest of `egress/`.
- **The record** gains `usage`: `model`, the five token counts, `web_searches`,
  `service_tier`, `geo`, `speed`, `request_id` (the provider's `request-id` header, to find
  the request in its logs) and `complete`. A stream that ended before `message_stop` is not
  complete: its input counts are exact, its output count is what had been reported.
- **Sent at once.** A model record is not held for the two-second batch, so the run's last
  request normally reaches the api before the worker finalizes. `task.result.usage` carries
  what was recorded by then; a record that arrives later still counts everywhere else.
- **A killed runner loses nothing:** its finished requests were recorded as they happened.
- Verify and probe Runs are recorded the same way, under their own kind.
- The proxy knows no prices.

### 4.4 Prices

`model_prices`:

| Column | |
|---|---|
| `model` | the id as the API returns it |
| `speed` | `standard` or `fast` |
| `over_prompt_tokens` | 0, or the prompt length above which this row applies (100000 for Claude Haiku 5.5's second row) |
| `input`, `output`, `cache_read`, `cache_write_5m`, `cache_write_1h` | USD per million tokens, decimal |
| `effective_from` | when the row starts to apply |
| `source` | `list` (with the date of the pricing page it was read from) or `admin` |

`pricing_rules`, one row: the price of 1,000 web searches and the multiplier for US-only
inference.

- **Seeded.** The migration fills both tables from the pricing page as it stands that day,
  for every model on it. Nobody types a list price.
- **Edited on the Providers page**, in a Prices section: the numbers and an effective date,
  for an install whose contract differs or when a price changes. An edit adds a row; older
  rows stay, so past requests keep the price they were charged. An effective date in the past
  reprices the requests since that date.
- **A model with no row** is listed first in that section, marked "no price", as soon as a
  request used it.

### 4.5 Pricing a request

The api prices each request when it stores it. The row is the one for the request's model
and speed, with the greatest `over_prompt_tokens` below its prompt length and the latest
`effective_from` before its time.

```
cost = (input × p.input + output × p.output + cache_read × p.cache_read
        + write_5m × p.cache_write_5m + write_1h × p.cache_write_1h) / 1,000,000
       × (us_multiplier when geo is "us")
       + web_searches × web_search_price / 1,000
```

- **`model_requests`** holds one row per request: the usage, the provider, the price row
  used and `cost_usd` as a decimal (no floating point anywhere in the sum).
- **Exact or flagged.** A request is given no cost, and a reason, when it has no price row,
  a tier other than `standard`, or a geography or speed the rules do not know. Totals then
  read "$4.12 and 3 requests without a price". Nothing is ever filled in with a guess.
  Entering the missing price prices those requests.
- **Incomplete requests** are priced on what was reported and counted apart.
- **`run_usage`** keeps the sum per run and price row: requests, tokens by kind, cost. It
  stays for good; `model_requests` rows fall under retention (§7).
- **A subscription provider** (`oauth_token`) is not billed per token. Its requests are
  priced the same way, shown as "at API prices", and left out of billed totals.

### 4.6 Where it shows

- **`task.result`** gains `usage` (`architecture.md` §4.3; unknown fields are ignored, so no
  version bump). `null` when the run made no model request.

  ```json
  "usage": {
    "cost_usd": 0.92612,
    "requests": 41, "unpriced_requests": 0, "incomplete_requests": 0,
    "billed": true,
    "models": {"claude-opus-5-5": {
      "requests": 41,
      "input_tokens": 18230, "output_tokens": 9120, "cache_read_tokens": 1204000,
      "cache_write_5m_tokens": 86000, "cache_write_1h_tokens": 0, "cost_usd": 0.92612}}
  }
  ```

  A bridge can then write the cost on the ticket; whether it does is the bridge's choice.
- **Task page:** cost, tokens and requests in the header; per model, with the price row
  used, in its detail. The routing decision's tokens (`runs.routing`) show beside it (§4.7).
- **Tasks list:** a cost column.
- **Overview:** a usage card for the last 7 or 30 days: tasks ended by state, cost and
  tokens, by project and by agent. `GET /api/usage?days=&group=project|agent|model|day` sums
  `run_usage` at read time.

### 4.7 What the number is

- It is the provider's own count for every request, times the price table. When the table
  matches the contract, it equals what those requests are billed.
- **The check** is the provider's usage report for the API key. With a key that only
  Exradius uses, a day's total there and here are the same (§9.1).
- **Not in it:** the routing decision (an OpenAI request made by the worker, not through the
  proxy; its tokens are in `runs.routing`), and whatever an MCP server or a tool spends on
  its own.

## 5. Process logs

- **Format.** `exradius/logs.py`, standard library only (the runner's bundle takes no new
  dependency): one JSON object per line with `ts`, `level`, `logger`, `msg` and the bound
  ids. `EXRADIUS_LOG_FORMAT=json|text`; the chart sets `json`, a shell keeps today's text.
  The operator (zap) and the egress proxy (slog) already write JSON.
- **Ids on every line.** `task_id`, `run_id`, `project`, `verification_id`, `build_id` live in
  context variables, bound where the work starts: the worker's message handlers, `execute`,
  `settle` and `finalize`; the internal API's run dependency; the runner's entry points. A
  line logged anywhere below carries them without passing them along.
- **One line per event.** `emit()` logs every event it publishes (type, state, previous
  state, reason). With that, filtering a collector by `task_id` gives the journey in order
  from logs alone. Further lines where a decision is made and no event exists: build wait
  started and ended, capacity wait, pod recreated, a span or usage report dropped.
- **Quiet where it is noise.** No access log for the internal port: a transcript post per
  message says nothing.
- Values of secrets are never logged; that rule does not change.

Collecting the lines is the installer's (§2). For the local loop, `make -C deploy/kind
dev-logs` may install a collector and Grafana next to the stack; that is a developer
convenience, not part of the chart.

## 6. Metrics

Prometheus text format on port 9090 of the api and the worker (`prometheus-client`; the
worker has no HTTP port today), and on the egress proxy (written by hand: it stays standard
library only). Run and build pods cannot reach 9090: their NetworkPolicy allows the api's
8001 only. The chart gets `metrics.serviceMonitor.enabled` (the `ServiceMonitor` that
`kubernetes.md` §15 names and the chart never got) for the api, worker, egress proxy and
operator, and `metrics.namespace` for the NetworkPolicy that lets the scraper in.

Labels are `project`, `agent`, `model`, `state`, `route`. Never a task or run id.

| Metric | Type | From |
|---|---|---|
| `exradius_runs{state}` | gauge, live states only | api, a query at scrape time |
| `exradius_runs_waiting{reason}` | gauge: `capacity`, `build`, `input` | api, query |
| `exradius_oldest_queued_seconds` | gauge | api, query |
| `exradius_events_unpublished` | gauge | api, query |
| `exradius_workers`, `exradius_operator_up` | gauge | api, query |
| `exradius_tasks_received_total{project,result}` | counter: `accepted`, `rejected` | worker, at intake |
| `exradius_runs_ended_total{project,agent,state}` | counter | worker, at finalize |
| `exradius_run_phase_seconds{project,phase}` | histogram: `queued`, `preparing`, `running` | worker, at finalize |
| `exradius_build_seconds{project,result}` | histogram | worker |
| `exradius_usage_tokens_total{project,agent,model,kind}` | counter | api, as it stores each model request |
| `exradius_usage_cost_usd_total{project,agent,model}` | counter | api, likewise |
| `exradius_usage_unpriced_requests_total{model}` | counter | api, likewise |
| `exradius_egress_requests_total{route,phase,allowed}` | counter | egress proxy |

Counters are counted where the thing happens, not queried from Postgres: a query-backed
counter drops when rows are deleted, which a scraper reads as a reset.

**Needs attention.** `GET /api/system/status` gains a list computed from Postgres at read
time, shown at the top of the Overview: a task queued for more than 5 minutes, a run waiting
for capacity for more than 10, a question unanswered for more than 3 days, events unpublished
for more than a minute, no live worker, a stale operator Lease, a model in use with no price.
The thresholds are constants.
This works with no metrics system installed; alerting through one is the installer's.

## 7. Full container logs and retention

Phase E, after the rest has been lived with. Two separate things.

**Full logs.** A span's tail is 4000 characters, and a service that stays healthy has no tail
at all. To keep whole logs:

- The reader has to be the operator. It is the only component that may read pod logs, and the
  only one that is there at the right moment: it deletes the pod of a run it fails or
  cancels before the worker finalizes.
- When a container ends, and before the operator deletes a pod, it reads the container's log
  (up to 10 MiB, the tail when longer) and posts it to
  `POST /internal/runs/{id}/logs/{generation}/{container}`. It authenticates as the egress
  proxy does: its ServiceAccount token, checked by a TokenReview with audience
  `exradius-api`. The api's NetworkPolicy admits the operator on 8001.
- The api stores it at `runs/<run_id>/logs/<generation>/<container>.log` in the object
  store. The span's row gets a "Full log" link, a signed download like the transcript's.
- A setup command can print a secret it was given, as it can into today's tails. Full logs
  keep more of it for longer; they are shown only to the admin.

**Retention.** Nothing is deleted today.

- `transcript_chunks` of an ended run duplicate the transcript file in the object store. They
  are deleted 7 days after the run ended, and `GET /api/tasks/{id}/transcript` then reads the
  file.
- `retention.days` (default 0: keep) removes, for runs ended longer ago than that:
  `egress_records`, `model_requests`, span logs and full logs.
- Tasks, runs, events, spans (without logs) and `run_usage` stay. They are small, and they
  are the history. A run whose `model_requests` are gone can no longer be repriced.
- The worker runs it once a day under an advisory lock, like `migrate`.

## 8. Decided against, and later

- **A log database inside Exradius.** One more stateful service to run, back up and size, for
  something every cloud already has. §3 and §7 keep what belongs to a task.
- **OpenTelemetry traces.** Spans map onto them directly (trace id from the run id), and an
  OTLP exporter can be added on top of `run_spans` later. It needs a collector and a trace
  store that an install does not have, and the task page already draws the journey.
- **The Agent SDK's cost figure.** §4.1.
- **Reconciling with the provider automatically.** Anthropic's usage and cost reports are
  an Admin API that needs an admin key. Comparing by hand is the check of §9.1; a daily
  comparison in the product can follow if the numbers ever drift.
- **Pricing the routing decision.** One small OpenAI request per routed task, made by the
  worker. Its tokens are recorded; a price row for it is later.
- **Other provider kinds.** Only `anthropic` exists. Bedrock and Vertex frame their
  responses differently and have their own price lists; a provider kind added later brings
  its parser for the proxy and its seed prices.
- **Budgets and limits.** §2.
- **Pod time as a cost.** The spans give the workstation's seconds and the config gives its
  requests; a "compute" line on the task page is cheap to add once someone asks.
- **Later, each its own note:** classifying failed runs by cause (harness, environment,
  model, delivery), as `diagnose.py` does for Verify; tool call counts and MCP error rates
  per run from the transcript; an audit log of admin actions.

## 9. Phases

Each leaves a working system. A, C and D are one or two commits; B is three (the proxy, the
prices and pricing, the panel).

| Phase | Content | Done when |
|---|---|---|
| A. Journey | `run_spans`, worker spans, the mirror of Run status, `/spans`, runner spans, the task page | a finished task shows every clone, service, setup command and session with its duration and tail; a cancelled and a failed one too |
| B. Usage and cost | the proxy reads usage; `model_prices` and `pricing_rules` with their seeds; `model_requests`, `run_usage`, pricing at ingest; Prices on the Providers page; `task.result.usage`, task page, Tasks list, Overview card | a task's cost equals, to the last digit, the sum worked out by hand from its requests and the price table; a model with no price shows its tokens and "no price", never a number; the checks of §9.1 pass |
| C. Logs | `logs.py`, the context ids, a line per event | `kubectl logs` of the worker, filtered by one `task_id`, reads as that task's journey |
| D. Metrics | `/metrics` on three processes, the chart's `ServiceMonitor`, "Needs attention" | a Prometheus in kind scrapes all four; a run held for capacity shows on the Overview |
| E. Logs and retention | §7 | a healthy service's whole log opens from the task page; chunks of an old run are gone and its transcript still opens |

A and B come first because every run until then loses its data for good.

### 9.1 To check in the first live run of B

1. **The same counts from two sides.** A run's token totals from the proxy equal the
   `model_usage` of the last result message in its transcript, per model. A difference
   means the proxy misses requests or misreads a stream.
2. **The provider's report.** With an API key that only Exradius uses, one day's tokens and
   cost here equal the provider's usage report for that key.
3. **Nothing changed for the agent.** With the proxy reading the stream, a session's first
   token arrives as fast as before and a long response is not held back.
4. **A killed run.** A run whose workstation is killed mid-request shows the requests that
   finished, and the cut one as incomplete.

## 10. Changes to contracts and docs

- **Internal API:** `POST /internal/runs/{id}/spans`; phase E adds
  `POST /internal/runs/{id}/logs/...` for the operator.
- **Egress records:** a model record gains `usage`. `egress/internal/proxy/audit.go` and
  `schemas/internal.py` are one contract: change both in one commit.
- **Admin API:** `GET` and `PUT /api/prices`, `GET /api/usage`.
- **`runtimes/base.py`:** unchanged. Usage does not pass through the runtime or the runner.
- **Messages:** `task.result.usage` (`architecture.md` §4.3, `integration-api.md`).
- **Run and Build resources:** unchanged. Phases A to D do not touch the operator.
- **`kubernetes.md` §11:** the model route reads usage from responses.
- **`kubernetes.md` §15:** "Durable record" names spans and usage; "api metrics are out of
  scope" goes; "Pod logs disappear with the Run" holds until phase E.
- **`providers.md`:** prices.
- **`ideas.md`:** "no per-run usage or cost recorded" is answered by phase B.
