# Keep Librus Calendar simple

Follow [the implementation plan](docs/simple-agenda-plan.pl.md). Implementation is authorized;
first run the read-only planning POC, then replace the old engine after its acceptance checks.

## One planner, one writer

- Read only message, announcement and school-calendar text; no attachment, image, PDF, OCR or external-link content.
- Keep one agenda in the existing SQLite database, runtime, Calendar, app timer and Netdata integration.
- Use one tool-free structured task per changed coherent snapshot: full new/changed texts, affected Calendar context, a compact whole-source catalog and an agenda with current school facts and open offer links. Keep decision history in SQLite.
- Do not retrospectively reanalyze processed ignored history. New automatic creates need an available changed body; catalog/context alone cannot authorize them.
- Advance only explicitly handled exact source versions atomically with local materialization. Preview, failure and stale input never advance the source ledger. Retention/deletion are version changes even with the same content hash.
- Measure the complete bounded input before calling; overflow fails visibly, without silent truncation or a bespoke paging engine.
- Replace both old message inference and multi-source matching; retire the rollout switch, retain useful read-only preview.
- Application code assigns stable IDs, validates and persists the plan, then uses the existing durable operation executor.

## Preserve intent and state

- Preserve IDs, ownership, history, approved hours, manual edits, rejections and one-choice offers; never reset the database. A materially new available changed confirmation of a previously uncertain standalone school trip may request same-action review with a new proposal revision; preserve the old rejection and require new approval. Repetition, context/catalog alone and closed offers cannot reopen it. Latest canonical human decision governs historical decisions.
- Check current Calendar state before applying; material changes to user-controlled entries and cancellations require approval.
- Review blocks affected actions only; keep dependent offer choices atomic. Missing sources or plan items never authorize deletion.
- Reconcile uncertain writes read-only before retrying; preview cannot mutate active decisions, queue or Calendar.
- External edits, decisions and policy/planner changes invalidate reuse; own successful writes advance content and authority baselines. Parent clicks and day/fetch clocks alone do not cause inference. Unchanged runs still reconcile and check health.


## Complexity, models and privacy

- Do not add blind model verification, certificates, lexical semantic rules, graph/vector databases, per-candidate calls or dynamic provider retry matrices.
- Delegate implementation with explicit scope and validation. Check the host catalog and choose the newest available Sol in Codex or Sonnet (`model: sonnet`) in Claude Code at `high`. Use `xhigh` only for demonstrated difficulty in a bounded task. Astra in Codex, Opus (`model: opus`) in Claude Code and efforts `max` or `ultra` require a later explicit request. Report any unavailable model or effort.
- Keep the application runtime explicitly configured as `gpt-6.1-sol/high` on both hosts. Worker selection does not change the planner model.
- Show a failed POC's concrete bad input/output and narrow cause before changing it; use a few meaningful acceptance scenarios.
- Keep real school data, credentials and deployment identifiers private; public examples are fictional. Read the installed Home Dev secrets policy for configuration/deployment. Do not create hourly Codex acceptance automations; keep the app hourly sync.

## Local historical comparisons

For a local historical comparison, use the existing frozen cohort described in
[local_eval/README.md](local_eval/README.md). Run `python -m local_eval verify`
first. Reuse its exact inputs, cutoff and isolated production reference on every
run. Never silently refresh, replace or expand the cohort. New collection
requires an explicit request. Report missing evidence separately from outcomes.

Codex: On the first request of a new chat, use `set_thread_title` to set a concise Polish title.
Format: `[Librus] Kontekst • Temat` (max 65 characters). Preserve manually assigned titles.

## Deployment requests

An explicit deployment request, including one made while fixing a bug, authorizes
the normal delivery steps through review, PR, green CI, merge, activation and
verification. Do not ask again for these steps or for routine fixes and retries
within scope. Keep the requested targets throughout the task.

- DEV means only DEV. PROD means only PROD, directly, without a DEV prerequisite.
- For both, deploy the same reviewed SHA to DEV first. Verify DEV before touching
  PROD. Stop promotion on failure. A merge alone never requests a deployment.
- Check the live operations registry for each requested target before choosing a
  deployment route. DEV and PROD have separate entries. Use an approved
  unprivileged deployment route when available. A verify-only entry is for
  verification. When the registry has no supported deployment action for the
  target, check the existing authorized launcher before declaring a blocker.
  Run PROD through the unprivileged operator with no sudo gate. For DEV, check
  only the dedicated helper's existing authorization as described in the skill.
- Follow the [deployment skill](.agents/skills/librus-deployment/SKILL.md).
  Preserve separate accounts, calendars and state. Wait for active writers and
  reconcile uncertain writes before retrying. Report verified SHA and health per
  target, and any remaining blockers. Keep new costs, access changes, destructive
  operations and security-sensitive settings outside routine authorization.
