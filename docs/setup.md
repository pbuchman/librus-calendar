# Configure your own instance

[Polski](setup.pl.md) · [README](../README.md)

The [offline demo](demo.md) is the fastest way to see the interface. The steps below enable real account access and are not executed by the demo.

## Prerequisites

- Python 3.12+, an isolated virtual environment, and the pinned packages in `requirements.txt`.
- A Librus Synergia account that can read the required messages.
- A private Google OAuth web client and an approved OpenAI project. Follow [direct setup](direct-integrations.md) for the account binding and provider configuration.

- Owner access to the chosen calendar. For the first connection use a fresh, paused store and the expected account file.
- For unattended deployment: Linux with systemd user services, Tailscale Serve with trusted identity headers, and optionally Netdata's Python collector.

The planner uses the model and effort in the protected provider configuration. Calendar requests use the Google API directly.

## Private configuration

Use `deploy/config.json.example` as a template for `~/.config/librus-calendar/config.json`. Every supplied JSON file must be an owned regular file with mode **0600**, inside a private directory. Keep configuration and credentials outside this repository. Replace all synthetic values before real synchronization.

| Field | Meaning |
| --- | --- |
| `calendar_id` | Exact Google Calendar ID, including a secondary calendar ID if used |
| `calendar_owner` | Verified authenticated owner's primary email; used for attendee safety checks |
| `tailscale_owner` | Only allowed Tailscale login identity |
| `allowed_hosts` | Exact Tailscale hostname and port; no wildcard |
| `allow_local` | Keep `false` for the private production UI |
| `backup_enabled` | Keep `false`; automatic database backups are intentionally disabled |
| `state_path`, `credentials_path` | Private SQLite/credentials locations; default under your home directory |
| `timeout` | Individual runtime timeout in seconds, from 1 to 300 |
| `monitor_url`, `monitor_output` | Optional localhost status endpoint and aggregate health output path |

`LIBRUS_CONFIG_FILE` selects a different JSON file; an explicitly selected missing file fails. An empty `LIBRUS_CONFIG_FILE` disables JSON discovery. `LIBRUS_<FIELD_IN_UPPERCASE>` overrides a field; for example `LIBRUS_CALENDAR_ID`, `LIBRUS_CODEX_BINARY` and `LIBRUS_ANALYSIS_MODEL`. `LIBRUS_ALLOWED_HOSTS` is comma-separated and `LIBRUS_ALLOW_LOCAL` is `0` or `1`. Unsupported JSON keys and malformed settings fail validation. There are no personal account defaults.

Create the credentials file in a protected editor, with this JSON shape:

```json
{"login": "YOUR_LIBRUS_LOGIN", "password": "<YOUR_LIBRUS_PASSWORD>"}
```

Use the private `credentials_path` and mode 0600. Never put a password in a shell argument, command history, repository or screenshot. `scripts/import_credentials.py` is an optional migration utility for an existing owned temporary `login password` file: it verifies the protected target before deleting the source. It does not log credentials.

### Optional SentryBox error reporting

Save `sentrybox.json` alongside the instance configuration in the owner-only `0700` directory. Use an owned regular file with mode `0600` and enter the assigned HTTPS ingestion DSN in a protected editor. Set `environment` to `staging` or `prod`. This example is fictional.

```json
{"dsn": "https://FictionalIngress@collector.example.test/1", "environment": "staging"}
```

Start the web service with this file in place. Each ordinary sync process reads it at startup. Removing the file disables delivery on the next web restart or sync. Unreadable or invalid optional configuration disables delivery and produces a generic local warning.

Reports cover unhandled panel and API errors, sync launch errors, Google OAuth grant persistence failures, and failed, interrupted or technically incomplete syncs. They contain structural error categories and stages, route templates, the installed release, limited application stack frames when available, and the random local sync run ID under `request_id`. Request data, exception messages, school and Calendar content, and credentials are excluded. Backlog alone, dry runs, demos and administrative commands do not report. An unavailable collector produces only a generic warning. Each event gets one short HTTPS delivery attempt with redirects disabled. The sync event is sent after the local worker releases its lock.

Each allowed code has a human-readable title and a suggested check. The message includes available evidence such as HTTP status, failure category, budget window and reservation, learner checks, collection coverage, blocking gaps, and confirmed writes. An unknown outcome requires read-only reconciliation before any write retry. A scheduled check does not guarantee replay. Search by the stable code and stage or use the request ID with `sync-diagnostics --run`. Only approved categories, flags, and bounded counters enter diagnostics. Grouping excludes per-run facts.

## Validate before enabling writes

After preparing the reviewed package as described below, select its installed interpreter. Use `-I` for every installed runtime command so the current directory, inherited `PYTHONPATH` and user site cannot override release code:

```sh
release_python="$HOME/.local/lib/librus-calendar/releases/FULL_SHA/.venv/bin/python"
"$release_python" -I -m app.cli status
"$release_python" -I -B scripts/probe_runtime.py
"$release_python" -I -m app.cli sync --dry-run
```

The probe is a **real calendar read** and checks access to the configured calendar. Dry-run uses the latest stored, learner-verified Librus data and a fresh Calendar read; supplied text goes to the configured planning service. It does not refresh Librus sources. Inspect the local pending proposals and review queue before resuming writes. An automatic update or cancellation of an event governed by a prior human approval, edit or rejection requires fresh approval of that change, including after reconstruction. Cancellation still requires explicit confirmation. New state starts with writes paused. After checking your account, source messages, dates, model and connector behavior:

```sh
"$release_python" -I -m app.cli pause-writes --resume
"$release_python" -I -m app.cli sync
```

To stop calendar writes again, run `pause-writes` without `--resume`. This does not stop ingestion or analysis. CLI options include `--state PATH` before the subcommand, `sync --credentials PATH --limit N` (1–100). The private configuration is still used unless explicitly replaced by environment settings.

## Packaged Linux releases and private access

Keep the editable source checkout separate from production. Production imports a wheel installed into `$HOME/.local/lib/librus-calendar/releases/FULL_SHA/.venv`; `$HOME/.local/lib/librus-calendar/current` selects the active release. Templates, CSS and schemas are included in the wheel. Python 3.12+ is required. Install development dependencies and build tools before preparing:

```sh
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python scripts/deploy.py prepare --sha FULL_SHA
```

Replace `FULL_SHA` with the exact reviewed 40-character SHA at clean checkout HEAD, reachable from a freshly fetched local `origin/main`. Preparation checks source and reachable-history privacy, runs offline tests in an isolated temporary home, builds/installs a wheel, and verifies installed imports/resources outside source. It never stops services, reads production state, makes a backup or changes the calendar. Release manifests record checked SHA, artifact/application hashes and the wheel's resource inventory. Validation binds installed application files and resources to that release's hash-verified wheel; older manifests recover the same contract from their recorded wheel, so additions in a later checkout do not invalidate a prior release. Preparation, including reuse, and target activation also require all resources declared by the invoking source checkout. Preparation must finish before a production outage. Re-running it reuses a verified existing release.

Private production files remain under `$HOME/.config/librus-calendar` and `$HOME/.local/share/librus-calendar`. Configure actual `config.json`, `credentials.json`, `web.env` and `monitor.env` before activation. The installer preserves existing values and refuses symlinks, unsafe paths and unrelated units before writing. `bash scripts/install_linux.sh --sha FULL_SHA` installs packaged units only and does not start them.

```sh
.venv/bin/python scripts/deploy.py activate --sha FULL_SHA
.venv/bin/python scripts/deploy.py verify
```

Activation first stops the sync timer and refuses to switch while a sync worker is running; it never terminates a calendar writer. Retry after the worker completes. Then it installs known units, switches `current`, and enables web, hourly sync and minute monitoring. The sync timer uses Europe/Warsaw, is persistent and limits each worker to 45 minutes. Every deployment validates the prepared package before stopping services.

For an explicitly planned migration from the exact known legacy units, preserve and validate the existing private state first, then run:

```sh
.venv/bin/python scripts/deploy.py activate --sha FULL_SHA --migrate-legacy --no-sync
.venv/bin/python scripts/deploy.py verify --no-sync
```

This starts web/monitor only. Keep writes paused until first-run acceptance, then enable the hourly timer and run normal verification. Only explicit migration replaces known legacy units and disables/removes their backup service/timer; unrelated administrator units are refused. No installer or deployment creates a database copy. Backups are intentionally disabled by `backup_enabled=false` and `LIBRUS_BACKUP_ENABLED=0`.

For new instances use [the private Unix socket setup](direct-integrations.md).
Existing loopback deployments on `127.0.0.1:8795` require a separately verified,
root-owned ingress record before activating Google OAuth. Preserve existing
Tailscale Serve routes. Never enable Funnel for the school panel.

## Netdata monitoring

As root, `deploy/install-librus-monitor.sh APP_USER` installs only owned collector/health files after full preflight. `--migrate-legacy` permits only exact known prior file hashes. A root-owned installed-file hash registry permits later managed upgrades and compatible rollback; arbitrary differences are refused. The script does not restart Netdata. Restart the Python worker or Netdata through a controlled host maintenance procedure to load the updated collector. On the first rollout with sync timer maintenance, load the updated collector before activating the release.

The minute monitor uses nonsensitive `monitor.env`, with `LIBRUS_CONFIG_FILE=` empty and the same identity/host as `web.env`. Its sandbox cannot read private credentials/configuration. Set `LIBRUS_STATE_PATH` to the same private database path as production config; use a literal private absolute path or `~` because systemd environment files do not expand `$HOME`. Set `LIBRUS_BACKUP_ENABLED=0` explicitly.

The exporter reads SQLite aggregates without initializing or migrating the DB and writes `/var/lib/librus-monitor/status.json`. It reports the actual timer state and keeps message bodies and credentials private. Disabled backups produce no backup outage, staleness or failure alarms.

When activation stops an active, enabled sync timer, systemd opens a 15-minute maintenance window. The updated exporter and collector use it only for the sync timer-down alert. Starting the sync timer ends maintenance, including a manual resume after `--no-sync`. A staged or interrupted activation expires on the original deadline, even if the timer remains down. Retrying with the timer already down preserves that deadline. After expiry Netdata evaluates the elapsed outage using its usual thresholds.

Open the **Librus synchronization diagnostics** chart (`librus_local.diagnostics`) for the current and last completed result, stage and safe failure cause. These changing labels stay on this informational chart, which has no alarms. Labels on alarm-bearing charts remain stable so Netdata preserves their warning/critical-to-clear transitions. Alarm emails use static descriptions pointing to the diagnostics chart; they do not embed the current cause text.

Five optional nullable fields extend the existing version-1 aggregate schema: `calendar_probe_result`, `calendar_probe_attempts`, `calendar_probe_recovered`, `calendar_probe_retries_24h` and `calendar_probe_recoveries_24h`. Older exporters/collectors can ignore these additions, and the updated collector accepts older snapshots. Missing or null evidence is **no data**, not success or zero retries. The new `librus_local.calendar_probe` chart shows absolute rolling 24-hour retry-start and successful-recovery counts; it is informational and adds no alarm rules. A successful second probe attempt does not increment sync failure state. Update the installed collector and restart its worker to see the new chart.

### Missing school data and delivery

The worker stores learner-verified Librus data before checking Google Calendar. In the private Sources panel each channel shows how many records were complete, partial or skipped. An incomplete list has an unknown remainder. A missing detail can leave the title and day usable. Historical values remain distinguishable from the current observation. Open the affected record from the list of problems or recent recoveries when it has a stored identity, or use `sync-diagnostics --run` for evidence from one run. A later successful sync does not establish that a specific missing field has been read again.

The collector reads only aggregate counts and the age of the oldest open gap. The `librus_delivery_blocked` alarm opens when a blocking problem is observed in three consecutive timer hours. Manual syncs and previews do not count as additional timer hours. Optional gaps stay in diagnostics. An enabled timer whose worker has recorded no attempt for over 195 minutes also opens the alarm. Timer, database, collector and unknown-write alarms remain independent. Existing failure, full-success age and queue age metrics remain available on their charts. During upgrade, a legacy exporter without gap history drives the new alarm with the previous warning thresholds until the first usable observation.

The impact alarm requests opening notifications only. To verify the Cloud mail route, use a temporary synthetic chart with the `librus_local.collection` context on a designated test instance, using the same scoped notification route. Supply `impact_blocked` values 0, 1, 0, holding each until the agent records the transition. Verify clear → warning → clear in Netdata and one opening message in the recipient inbox. Leave production snapshots and school records untouched. Record an untested Cloud route as pending. Cloud email also has notification-type settings per Space or Room. Check the target route before changing any shared subscription. [Netdata Cloud notification settings](https://learn.netdata.cloud/docs/alerts-%26-notifications/notifications/centralized-cloud-notifications/manage-notification-methods)

## Diagnose a synchronization alert

Read the report on the application host. An alert can refer to a run that has already recovered. Use the alert time with its UTC offset to select the run. The report includes the first subsequent fully successful synchronization, if recorded.

```sh
release_python="$HOME/.local/lib/librus-calendar/current/.venv/bin/python"
"$release_python" -I -m app.cli sync-diagnostics
"$release_python" -I -m app.cli sync-diagnostics --at '2030-04-09T09:37:00+02:00'
"$release_python" -I -m app.cli sync-diagnostics --run "$run_id"
```

The default selects the latest run with an incident. `--at` selects the last run with an incident by that time and returns its complete available history. `--run` also accepts successful runs. Use the local run ID returned by the first two commands. An explicit global `--state PATH` before the subcommand also works when runtime configuration is broken. The reader opens SQLite in read-only mode. It does not initialize the application database or contact either provider.

Read events in order. Each records the stage, operation, last checkpoint, predicate, decision and structural evidence. Observations supply context for the incidents, including retries, verification and local journal outcomes. For a Calendar request mismatch compare the lifecycle records, the method, calendar equality, field types and the synthetic event lists. To reproduce a reordered batch, construct the requested and observed lists from those aliases and call the runtime validator with a fake connector. For a changed Librus response, use the fictional fragment supplied for a supported shape and exercise the corresponding parser with a fake response. The absence of a reproducible fragment, a timeout with no later observed step or an unrecognized shape leaves the underlying cause open.

For inbox pages and learner profile reads, the client waits two seconds and repeats the same GET once after a recognized timeout, connection reset or premature disconnect. An unclassified connection error, TLS or proxy failure, HTTP error, invalid session or parsing error cannot trigger this retry. The client never replays a login, month selection, message body read or Calendar write through this mechanism.

Use `sync-diagnostics --run` to see recovered reads even on successful runs. In the `source` observations, sum `count` separately for `retry_succeeded` and `retry_failed`. The `transport_cause` field identifies the first failure without exposing exception text. The worker counts a recovery only after the step passes its usual session, learner and response checks. If the second request fails, the incident describes that final failure.

The private SQLite table `sync_incidents` follows the existing 90-day synchronization retention. Each stored report is limited to 32 KiB. Repeated identical events have a count and first/last timestamps. When the report is full it preserves the first and latest incident and counts omissions. A checkpoint can survive an interrupted worker. Older runs report their original stage, result and error with `detail_status=unavailable`. Pre-database startup failures identify their stage in the sync unit's systemd journal. Reports are local diagnostic input for offline tests, outside the Netdata export and Calendar write decisions.

For a `tool_result_rejected` event with `shape=lifecycle_error`, look for `lifecycle_failures`. It groups error signals by lifecycle stage (`started`, `updated` or `completed`). The optional `http_statuses` list at each stage holds up to 12 distinct codes from explicit numeric HTTP error status fields. `http_statuses_truncated` marks a longer list. Earlier reports retain the details their release recorded.

### Calendar snapshot timeouts

During a sync the Calendar reader can repeat one timed-out event GET after a short
random delay. All snapshot reads share that single extra request, including the
final freshness check. A known non-200 response, a spent retry or insufficient
time prevents another attempt. The policy never replays a write. An incomplete
snapshot still blocks planning or materialization.

Use `sync-diagnostics --run` to find `read_timeout` observations. The decision
is `recovered`, `failed`, `budget_exhausted`, `deadline_exhausted` or
`not_eligible`. The phase identifies connection setup (including TLS), request
transmission, response headers, response body or an unknown step. A second
timeout records `retry_phase` separately. A recovered read alone produces no
SentryBox alert. On failure check `calendar_timeout_phase`,
`calendar_retry_outcome` and, when available, `calendar_retry_timeout_phase`.
These fields contain no event identifiers, URLs or exception text.

## Calendar verification

A read-only Google API probe checks the calendar binding before processing writes. A failed probe blocks dispatch. Historical diagnostics from prior releases remain local.

### Reproducing a rejected school-calendar row

The existing synchronization diagnostics table shows an optional structural outline for rejected calendar identities/routes and forms. The outline is stored in the same bounded `sync_runs.diagnostics` history (at most 512 records and 128 KiB); older records without it, including count-only form evidence, remain readable. Initial reads, month selection and restoration preserve the safe evidence and the original primary failure.

For `calendar_form_count`, evidence records the actual `form_count` and a descriptor for each of the first 16 forms in document order; `omitted_form_count` explicitly counts any additional forms. Each descriptor contains its one-based position, nearest eight ancestor/self tag categories (`tag_path`), method (`get`, `post`, `dialog`, `other`), control counts by closed type categories, and counts of recognized field categories. Controls belong to their nearest enclosing form; externally associated controls are not included. Nested forms remain visible in the tag path. Unknown tag names become `other`.

`identity_category` reports only whether the ID equals the expected calendar-form ID, is missing, or is another ID (`expected_calendar_id`, `missing_id`, `other_id`). `action_category` is `calendar` for the exact trusted calendar route, `known_source` for one of the other three exact read routes, `same_origin_other` for other URLs on the expected HTTPS origin without user information, `untrusted` for other targets, or `invalid` for malformed targets. Query strings and fragments prevent an exact trusted-route match. An omitted action resolves to the current calendar route; an omitted method is `get`. These categories do not authorize submission or infer the purpose of an additional form.

Recognized fields are limited to the already observed exact control shapes: month/year selects (`month`, `year`), the known hidden request-key field (`request_token`), and the known language select (`language`). All remaining controls count as `other`; a password input is a control type, not evidence of a login form. Input types are `input_hidden`, `input_text`, `input_password`, `input_search`, `input_checkbox`, `input_radio`, `input_submit`, `input_button`, or `input_other`; other control types are `select`, `button`, and `textarea`. Only counts are retained. Field names, input values, tokens, option text, form IDs, raw URLs, HTML and personal content are never copied. The panel explicitly leaves unrecognized forms' purpose undetermined. The parser continues to reject multiple forms, even when one has the expected signature.

Cell evidence contains only closed enums and bounded counts: `tag_path` is the nearest eight ancestor/self tags ending at the cell (stopping at the day container); `child_tags` lists distinct direct child tag categories; `child_count` counts those direct element children; `row_cell_count` counts direct `td`/`th` children of the parent row. `attribute_categories` lists known attribute names present on the cell or its descendants. Unknown tag and attribute names collapse to `other`. `provider_type` is `cancelled_lessons`, `substitution` or `unknown`, based on a known leading provider heading. No raw HTML, text, IDs, dates, URLs, attribute values, class strings or style values are retained in diagnostic evidence.

To make a fictional regression fixture, use the outline inside the existing `calendar_page` test helper. For example, `div / table / tbody / tr / td`, child tags `br`, attribute category `style`, type `cancelled_lessons`, child count 1 and row cell count 1 correspond to this shape inside the day container:

```html
<table><tbody><tr><td style="color: gray">Odwołane zajęcia<br>Example Teacher na lekcji nr: 4 (Example subject)</td></tr></tbody></table>
```

The helper already supplies the day container and its direct table. Pass only the inner `<tbody><tr>...</tr></tbody>` (or `<tr>...</tr>`) as `events={16: row}`; passing the whole table would create an intentionally rejected nested shape.

Replace all narrative content with fictional text and use arbitrary presentation values. An `other` category deliberately cannot reconstruct the original name/value; investigate an unknown shape through an authorized private read before extending recognition. The accepted cancellation notice requires the exact leading `Odwołane zajęcia` heading separated by `br`, a direct single-cell day-table row, and inert text only. It is retained as an ambiguously identified informational substitution. It does not authorize personal Calendar creation or cancellation.

### Private form captures

Calendar form failures also attempt a private technical capture from the exact
parsed response that failed validation, including initial, selection and restore
responses. During normal application sync the capture directory is
`calendar-form-diagnostics` beside the SQLite state file. It is owner-only (`0700`),
with owner-only files (`0600`) named `form-<opaque-id>.json`; at most the latest 100
owned matching captures are retained, each bounded to 128 KiB. Unsafe ownership,
permissions or symlinked paths fail capture without replacing the original
collection error. The normal diagnostic panel and status contain only
`private_capture_status` (`written`, `capture_failed`, `not_configured`) and an
opaque `private_capture_id` when written. Resolve that ID locally in the private
directory; technical names and routes are never copied into normal diagnostics.

Private captures contain bounded form/control identifiers, static route segments,
ancestry and boolean visibility/handler hints. They exclude field values, query
strings, fragments, hosts, URL credentials, text, options, raw HTML, scripts,
styles and handler contents by construction. Identifier filtering heuristically
redacts numeric, encoded, email-like, long and token-like names and reports
redaction/omission counts. Identifiers matching field or decoded action-query/fragment
values in that response are also suppressed using temporary in-memory comparisons.
Arbitrary unknown attribute values cannot be proved nonsensitive by this filter.
Short static-looking names can still have ambiguous meaning: a capture supplies
technical clues, not proof of a form's purpose. Keep these artifacts private.
Unknown/extra forms remain collection failures and are never submitted.


## Single-agenda operation

Normal `sync` collects all required source kinds and reads current owned Calendar state before planning. Collection failure is not an empty successful source list. The selected learner/class must stay verified. The configured planner is `gpt-6.1-sol/high`; no per-source extractor/matcher/verifier chain or activation receipt is used.

The complete model request has a 320,000-byte UTF-8 operational input limit, measured before calling the model. This byte cap is not a provider token-capacity estimate. Only repeated field names are encoded once: `source_catalog` uses `columns`/`rows` with columns `id, kind, content_hash, deleted, retained, body_available`; agenda `links` use rows with the shared root header `agenda_link_columns` (`source_id, source_hash, source_quote, relation`). Row values and order, full selected source bodies, quotes, decisions, actions, Calendar state and offers are unchanged. Missing/extra row fields fail explicitly; absent fields are never replaced with null. Internal snapshots, validation, source ledger and materialization retain dictionaries. The policy hash changes the request/cache identity without reselecting processed source history. Overflow fails visibly without truncation or paging, retaining the measured byte count, limit and section breakdown in technical diagnostics.

If the final encoded request still exceeds the limit, planning fails before a model call or source-ledger progress. The failed plan metadata and authenticated panel show total/limit bytes, source/catalog/agenda counts, and byte sizes for the fixed sections `sources`, `source_catalog`, `agenda`, `offer_groups`, `preferences`, `unsettled_operations`, `envelope`. Section sizes measure the encoded JSON values; `envelope` is the remaining field names, separators, headers and explanatory prompt text, so all sections sum to the measured total. Only numbers and fixed section names are recorded, never input text or IDs. Legacy failures without a breakdown remain readable. Reproduce a future overflow with fictional padding in the measured dominant section; do not drop bodies, quotes or history, automatically raise the limit, or replay processed sources to make it fit. A cap change requires a deliberate, explicitly authorized decision and boundary validation; it does not establish provider token capacity.

```sh
release_python="$HOME/.local/lib/librus-calendar/current/.venv/bin/python"
"$release_python" -I -m app.cli status
"$release_python" -I -m app.cli agenda-preview
```

`agenda-preview` and `sync --dry-run` use the latest stored, learner-verified collection and fresh read-only Calendar state. They do not log into Librus or refresh sources. An unverifiable learner binding prevents planning. They save only an isolated preview, not active decisions, groups, operations or Calendar mutations. Inspect `/preview` privately; it records when sources were collected. A normal sync can reuse an exact unchanged preview only after checking current source, agenda, Calendar and decision state. Normal CLI output contains aggregates, not plan text.

The private web API keeps `/api/messages`, `/api/proposals`, `/api/proposal-groups` and paginated `/api/sources`. `/api/actions/{id}` shows a shared action and all supporting sources. `/api/agenda` returns separate latest active-plan/preview metadata and the stored whole preview. `/api/source-previews` remains read-only historical data labeled `legacy-source-planner`; it is not current engine readiness. No preview inference or activation endpoint runs in the web process.

Upgrade in place with the existing database path. Stop new hourly runs, let any writer finish and reconcile unknown outcomes. Prepare the reviewed package, then use canonical `activate` and `verify`; preserve configuration, write pause and journals. Initialization idempotently links existing events/proposals/actions without resetting state or creating Calendar events. Do not create a fresh replacement DB, copy/restore SQLite, replay all historical messages or run the retired per-source activation/reanalysis commands. Resume the same hourly app timer after verifying retained IDs/decisions, no duplicates, no unknown operations and healthy source collection. No additional service or Codex acceptance automation is needed.

## Retention and recovery

The ordinary sync and `prune --days 30` retain minimal IDs, hashes, human decisions, ownership, future facts, cancellation tombstones and every durable journal. `prune` previews by default; `--apply` clears expired narrative source/plan/audit content in place. Full unknown/inflight operation intent survives. Technical sync/probe history has its separate 90-day window. Pruning never changes Calendar and creates no backup.

Prefer a reviewed forward fix after failure; keep the current database and operation journal. A prior code package is usable only after explicit schema/journal compatibility checks. Never restore an older SQLite database: it can lose proof of external writes and cause duplicates. Review visible `agenda_*` failure codes and pending/failed sources; context overflow and malformed/stale plans refuse writes rather than silently dropping input. The read-only monitor exports technical outcomes and aggregate counts. The delivery alarm uses the scheduled observations described in the monitoring section.

For local development use `scripts/ui_fixture.py --port 8796` with temporary fictional data. Real school data, configuration, snapshots and plan output stay outside Git and public screenshots.

## Future human-choice examples

This optional feature is disabled on existing installations. It adds one table to the same SQLite database and does not create another model, service, scheduler or training job. Existing decisions remain exact-action constraints. They are never imported as participation preferences.

After the owner authorizes automatic future choices, use a protected administrative boundary receipt. It must contain `kind=administrative_bulk_cleanup`, `created_at` with an explicit timezone, `excluded_from_preference_learning=true`, and complete `preexisting_proposal_ids_excluded_from_future_examples` / `preexisting_group_ids_excluded_from_future_examples` arrays. The receipt contains private IDs and must be an owned regular file with mode 0600. It is boundary metadata, not a database backup. Complete ordinary upgrade verification and a read-only agenda preview before enabling:

```sh
python -m app.cli preferences-enable --receipt-file /private/path/boundary.json
python -m app.cli preferences-status
```

The CLI acquires the application sync lock, validates receipt coverage and persists the boundary through the application API. It never contacts Calendar. Repeating the same boundary is safe; another boundary is refused. No existing decisions, queue records or Calendar entries are rewritten. Do not insert synthetic examples into a real installation. A zero-example live preview proves only compatibility with that state, not successful learned choices.

Only explicit `approve` / `ignore` calls for create proposals created after the cutoff and outside the excluded IDs become examples after enablement. A supported group select/reject records one participation choice; unselected date options are never separate negative preferences. Identical resubmissions are deduplicated. A later different choice remains visible as opposing evidence. Automatic Calendar results, ordinary sync bookkeeping and the historical administrative cleanup are not examples.

The planner sees the latest50 human examples, with total/used/omitted counts; all rows remain in the private ledger. Example descriptions have a 400-character excerpt and an explicit truncation flag. Omitted details must not justify confident similarity. The complete source/agenda safety context is still measured without truncation and fails visibly if it exceeds the existing input budget. This documented preference window prevents a growing learning history from blocking ordinary synchronization.

At least two independent, consistent examples from different sources are required for learned standalone acceptance or decline. The same SOL/high task judges similarity and must consider every relevant opposing example in the supplied window. The application validates cited IDs, outcomes and source independence; these structural checks cannot prove semantic similarity or detect a contradiction the model fails to identify. A similar title alone does not authorize participation. Uncertain applicability/dates, material human edits, cancellations, duplicate/unknown-write conflicts and one-of-many offer selection still require review. Clear ordinary school duties retain their existing automatic behavior.

Learned creates carry the cited IDs, action/context hashes and applied-plan binding, without `user_approved`. Queueing and claiming recheck that proof; changed example context or action content refuses execution and requires review. An applied plan stores the reason for acceptance/decline, and Calendar descriptions identify learned acceptance. No automatically applied action creates another learning example. Compact human-choice ledger content is retained independently of the ordinary 30-day source-text pruning window.

## Project commit identity

Set this checkout's email with `git config --local user.email ADDRESS`, using the public address defined by `PROJECT_COMMIT_EMAIL`. Check that `git var GIT_AUTHOR_IDENT` and `git var GIT_COMMITTER_IDENT` both resolve to that address. [Project privacy scanner](../scripts/check_public_tree.py)

Create merge commits locally with that identity. Run the CI privacy and identity check from the commit you intend to push.

```sh
python3 scripts/check_public_tree.py --working-tree --all-history --check-commit-identity
```
