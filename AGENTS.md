# Keep Librus Calendar simple

Follow [the implementation plan](docs/simple-agenda-plan.pl.md). Implementation is authorized;
first run the read-only planning POC, then replace the old engine after its acceptance checks.

## One planner, one writer

- Read only message, announcement and school-calendar text; no attachment, image, PDF, OCR or external-link content.
- Keep one agenda in the existing SQLite database, runtime, Calendar, app timer and Netdata integration.
- Use one tool-free structured task per changed coherent snapshot: full new/changed texts, affected human/Calendar context, compact whole-source catalog, whole agenda, decisions and offers.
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
- External edits, decisions and policy/planner changes invalidate reuse; own successful writes advance content and authority baselines. Day/fetch clocks alone do not cause inference. Unchanged runs still reconcile and check health.
- Preference learning is explicit opt-in and future-only. Import only the protected administrative cutoff/excluded IDs, never old decisions as examples. Record examples only at supported human decision APIs; automatic bookkeeping and administrative cleanup are excluded.
- Use the same SOL/high task with an explicit latest50 compact example window. Require two independent consistent choices before automatic standalone participation/decline; model judges similarity. Preserve manual changes, cancellations, audience/date checks, unknown-write reconciliation and human one-choice offers. Never invent a human approval flag; bind learned creates to the applied plan, example context and action content at queue/claim time.

## Complexity, models and privacy

- Do not add blind model verification, certificates, lexical semantic rules, graph/vector databases, per-candidate calls or dynamic provider retry matrices.
- Delegate implementation with explicit scope and validation. Check the host catalog and choose the newest available Sol in Codex or Sonnet (`model: sonnet`) in Claude Code at `high`. Use `xhigh` only for demonstrated difficulty in a bounded task. Astra in Codex, Opus (`model: opus`) in Claude Code and efforts `max` or `ultra` require a later explicit request. Report any unavailable model or effort.
- Keep the application runtime explicitly configured as `gpt-6.1-sol/high` on both hosts. Worker selection does not change the planner or preference-learning model.
- Show a failed POC's concrete bad input/output and narrow cause before changing it; use a few meaningful acceptance scenarios.
- Keep real school data, credentials and deployment identifiers private; public examples are fictional. Read the installed Home Dev secrets policy for configuration/deployment. Do not create hourly Codex acceptance automations; keep the app hourly sync.

Codex: On the first request of a new chat, use `set_thread_title` to set a concise Polish title.
Format: `[Librus] Kontekst • Temat` (max 65 characters). Preserve manually assigned titles.
