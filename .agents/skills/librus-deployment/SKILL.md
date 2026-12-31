---
name: librus-deployment
description: Prepare, deploy, verify, and recover the Linux Librus Calendar application using its canonical SHA-addressed packaged release scripts, private external configuration, systemd user units, and optional Netdata monitoring.
---

# Librus Calendar deployment

Use this skill for Librus releases, initial migration from the known legacy user units, live release verification, and compatible code recovery. The canonical implementation is `scripts/deploy.py` in the Librus repository; invoke it instead of duplicating installer shell commands. Read [operations](../../../docs/operations.md) for accounts, service configuration and recovery. Update that chapter and this procedure together when the release process changes.

## Authority and privacy

Follow the user's explicit deployment authorization; do not invent an extra approval gate. Confirm the intended source SHA and migration policy within that authorization. Never publish credentials, account values, message bodies, database files, logs or private evidence. Public examples use `$HOME`, reserved domains and generic user names. Keep configuration under `$HOME/.config/librus-calendar`, state under `$HOME/.local/share/librus-calendar`, and private development evaluation outside Git.

Production runs an installed wheel in `$HOME/.local/lib/librus-calendar/releases/FULL_SHA/.venv`; `current` points to the selected release. Always pass `-I` to installed release/current Python runtime commands, including manual status, sync and administrative operations, so inherited `PYTHONPATH`, the current directory and user site cannot select checkout code. Service units already enforce `-I`. Package resources include templates, CSS and runtime schemas. Do not modify a release in place.

Backups are disabled intentionally (`backup_enabled=false`, `LIBRUS_BACKUP_ENABLED=0`). Neither prepare, installer, activation nor recovery creates a database backup. Do not copy/restore SQLite during deployment or code rollback: that would discard external-write evidence. Retain or delete old state only according to the explicitly authorized migration policy.

## Routine upgrades

When a versioned GitHub Release is requested, follow the
[publication procedure](../../../docs/development.md#wersja-pakietu-i-github-release).
Match the tag commit and the wheel's SHA-256 to the reviewed main commit
and CI wheel. Keep using the launcher below. Check the same bytes on
each installation. A published release alone does not verify a deployment.

Use the requested targets only. An explicit deployment request covers delivery
through verification without repeated confirmation. First check the live
operations registry for each requested target. DEV and PROD have separate
entries. Check which deployment actions each entry supports and prefer an
approved unprivileged deployment route where available. Check `deploy_targets`
in `codex-ops projects list`. If deployment is unavailable through the registry,
check the canonical launcher and its existing authorization for the target
before declaring a blocker.

Use the existing Linux operator checkout, clean at the reviewed, freshly fetched
origin/main SHA. Verify the repository, account and CI conclusion first.
Preserve the reviewed commit when fast-forwarding is allowed. A new merge SHA
needs its own full CI.

For both targets, run DEV and PROD separately. Verify DEV through its registry
entry and check synchronization before starting PROD. Run each requested
command with `--dry-run` first to check artifact selection
and digest, then without the flag. Dry-run success proves only artifact
selection and integrity.

```sh
.venv/bin/python scripts/release.py dev
.venv/bin/python scripts/release.py prod
```

The launcher downloads one wheel from a successful same-repository CI run for
that commit. If expired, dispatch ci.yml on main and verify success. For a PROD
release, run the launcher as the unprivileged operator against the packaged user
installation. Skip sudo checks for PROD. Before installation check the
directories under `deploy/` including the directory itself. The installer copies
their modes. If any allow group or other writes, use a clean checkout of the
same reviewed SHA created with `umask 077`. Never relax release validation.

The current DEV launcher invokes
`sudo -n` only for its dedicated helper. Skip generic `sudo -n true` checks.
If validating existing sudo authorization for DEV, check the dedicated helper
and run the validation and launcher in the same SSH PTY. Non-PTY runs and
different parent processes can have different sudo timestamps. Try existing
noninteractive authorization first. If authentication is required, use the
session's approved authentication method in that terminal before asking the
owner. Never store credentials or their locations in this repository.

Both targets must already be provisioned. Stop the dependent operation on
denial. Keep privilege and security settings intact and credentials private.
For a combined release, verify DEV on the reviewed SHA before deploying it to
PROD. Verify each selected installation independently through its own
operations registry entry and check sync health. Report partial success.
After a failure, inspect the active release, timers and writer state and
reconcile uncertain writes before retrying within existing authority.
Use the separate migration procedure for initial setup or schema handoffs.

## Manual prepare and test

Use a clean Git checkout at the reviewed exact 40-character SHA, reachable from locally fetched `origin/main`. Fetch in the normal authorized source workflow before preparation. The script does not fetch or publish. Follow the [development setup](../../../docs/development.md#środowisko-lokalne) with Python 3.12 and `requirements.lock`. Run `prepare` with that interpreter so the offline tests use the same pinned dependencies as CI.

Run from the Librus repository:

```sh
.venv/bin/python scripts/deploy.py prepare --sha FULL_SHA
```

Preparation validates the source, runs full offline tests in an isolated temporary home, scans source and complete reachable history, builds a wheel, installs dependencies into a separate release, verifies imports/resources outside the checkout, and records artifact/application hashes and the wheel's resource inventory. Each installed release is validated against its own hash-verified wheel and recorded application files; older manifests derive their resource inventory from their wheel. Preparation, including reuse, and target activation also require the invoking source's full resource list. All preparation completes before services stop. An existing verified release is reused; no service commands or production database access occur during preparation.

The offline UI fixture uses temporary fictional state and no external clients. Use a separate development port. Keep real school data and plan output outside Git.

## Existing state upgrade

Keep the existing private database path and configured learner/calendar binding. Stop new old-worker runs, allow any active writer to finish and reconcile unknown outcomes. The new initialization idempotently links existing messages, proposals and owned events into the shared agenda; it preserves IDs, decisions, approved hours, groups and journals. Never reset, copy or restore SQLite, create a fresh replacement target, or run the retired source activation/message reanalysis workflow.

Use the prepared release interpreter with `-I` for status and `agenda-preview` (equivalently `sync --dry-run`). Preview uses the sources available in SQLite for the verified learner, including data saved during partial collections, without fetching Librus again. A blocking gap can keep older, unconfirmed text out of planning. Preview uses fresh, read-only Google Calendar state and may send source text to a paid model. It records the source collection time and keeps the preview plan separate from active decisions and the write queue. Check sync diagnostics for coverage and recorded gaps. A failed or stale preview grants no write authority. Normal sync freshly collects and rechecks sources, decisions and Calendar before materializing a plan. Inspect preservation, review and unknown states before resuming writes. `prune` remains preview-only unless `--apply` is authorized by the retention policy; keep all journal and ownership evidence.

## Activate

For normal releases:

```sh
.venv/bin/python scripts/deploy.py activate --sha FULL_SHA
```

For the explicitly authorized initial migration, preserve and validate the existing private state/configuration first, then use:

```sh
.venv/bin/python scripts/deploy.py activate --sha FULL_SHA --migrate-legacy --no-sync
```

Only exact known legacy unit contents may be replaced. Arbitrary different units and unsafe symlinks are refused before writes. Activation stops the hourly timer and refuses to switch while a sync worker is running; it never kills a calendar writer. Retry after completion. Missing units on a fresh install are handled. `--no-sync` starts web and monitor only; enable the sync timer after the explicitly planned first-run acceptance. Existing secrets remain untouched. Legacy backup units are disabled and removed only by explicit migration activation.

`bash scripts/install_linux.sh --sha FULL_SHA` installs units only; it does not activate the release or start services. Production remains on loopback port 8795 and its existing private Tailscale Serve route on 8445. Preserve all other Serve routes and never enable Funnel.

The optional root Netdata installer is `deploy/install-librus-monitor.sh APP_USER`; append `--migrate-legacy` only for explicitly authorized replacement of known prior collector files. It does not restart Netdata. Use a controlled Netdata or Python worker restart to load the collector. On the first rollout with sync timer maintenance, load the updated collector before activating the release.

Activation opens a 15-minute systemd maintenance window when it stops an active, enabled sync timer. The updated exporter and collector use the window only for the timer-down alert. Resuming the timer ends the window. Staged and interrupted activations expire automatically. Retrying with the timer already down never renews the window.

## Verify and recover

```sh
.venv/bin/python scripts/deploy.py verify --no-sync
systemctl --user enable --now librus-sync.timer
.venv/bin/python scripts/deploy.py verify
```

Use `--no-sync` only during the planned staged migration. Verify the selected release SHA and hashes, installed app/resources, web and monitor units, the configured read-only database aggregates, owner-restricted Tailscale access, hourly Europe/Warsaw timer, minute monitor timer, and Netdata collector freshness. The monitor's nonsensitive `monitor.env` must specify the same state path as production config because its sandbox cannot read private config/credentials. It must disable backup policy explicitly. Disabled backup alarms are intentional; sync, web, database and collector faults remain active.

Prefer forward recovery. Stop new scheduled runs, let an active writer finish, keep SQLite and its operation journal intact, repair code/configuration, prepare a reviewed new SHA, and activate/verify it. A prior packaged release can be activated only after confirming it supports the current database schema and journal. Check out that reviewed prior SHA cleanly, reachable from `origin/main`, and invoke the same `activate --sha PREVIOUS_FULL_SHA`; do not restore an older database. Keep writes paused until unknown outcomes are reconciled. No extra user approval is needed for steps already authorized.
