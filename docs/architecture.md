# Architecture, safeguards and privacy

[Polski](architecture.pl.md) · [README](../README.md) · [Setup](setup.md)

The system reads message lists and bodies directly from Librus Synergia over HTTPS. It does not consume Gmail notifications. Local SQLite state separates discovery, full-message fetching, AI analysis, proposed actions, durable operations, verified calendar snapshots and technical health history.

`app/librus_client.py` handles authentication and collection, and `app/sync.py` runs the locked worker. In the candidate, the planner receives one structured input. The Responses adapter has no tools or write authority. A separate Google Calendar REST adapter reads and writes only the bound calendar. `app/core.py` enforces write and journal policy. The FastAPI/Jinja inbox shows stored sources, events and decisions; the week grid in the docs is a fictional illustration.

## Decisions and write safety

Clear future school actions with source evidence may be automatic when writes are enabled. School preparation tasks, classroom activities and deadlines are assessed per action. Optional extracurricular creates require participation approval even when their date is clear, with a narrow opt-in exception for standalone participation backed by at least two independent consistent future human-choice examples. Unknown scope, ambiguous dates, overlapping/duplicate starts, unsafe event state and cancellations need review. Ordinary analysis cannot approve a cancellation or infer registration from unrelated choices. The same planner judges example similarity; structural citation checks do not prove semantic correctness. Saved historical decisions constrain their exact actions only. The explicit latest50 example window and remaining hard guards are described in [setup](setup.md#future-human-choice-examples).

Explicitly alternative dates for one optional offer are stored as one durable group tied to the source message. The review queue and message detail show the full group independently of the legacy proposal-list limit, with no date selected by default. Past dates remain visible but cannot be chosen. Selecting a future option atomically queues that option and closes its siblings; rejecting closes the entire offer. A revision and source check prevent stale decisions; individual proposal actions cannot bypass the group. A closed group retains its selected or rejected state. Recurring series and separate obligations are not grouped merely because they share a message or title.

Dates use Europe/Warsaw and distinguish timed events from all-day reminders/deadlines. Exact deadline times are retained in the title/description while the calendar representation remains one all-day entry. The app rejects invalid or ambiguous DST times. A timed event lacking an end may use a clearly disclosed one-hour default.

Each new title receives one `[Librus]` prefix. The description stores a source quote, message reference, ownership marker and the operation's frozen synchronization-start timestamp. The timestamp is preparation time, not write completion. These source references also become private data in the destination calendar.

The worker verifies the exact configured calendar's write access, restricts changes to app-owned entries, excludes external attendees and sends no invitations. Existing entry fingerprints detect manual calendar changes. A stable operation marker supports idempotency; unknown external outcomes undergo read-only reconciliation instead of blind retries. Cancellations require explicit confirmation and preserve tombstones. Pausing writes or dry-run prevents calendar mutations; it does not make fetching/analysis offline.

## Provenance and health

Message analysis stores the actual runtime-reported model, reasoning effort, prompt version and decision reason. Missing legacy provenance stays unknown; merely opening the database does not invent it or backfill history. A synthetic demo uses visibly labeled synthetic provenance and invokes no model.

Full sync success is distinct from last attempt, dry-run, paused state and partial progress. The hourly worker persists sanitized technical stages, durations and error codes; a full success requires no automatic pending work or unknown outcomes. Proposals awaiting parent review do not necessarily block technical sync success. The read-only Netdata export contains aggregate health metadata, not message contents; a green health indicator is not proof that the model understood a message correctly.

The `librus_local.diagnostics` chart distinguishes the current attempt result/stage from the latest completed synchronization result/stage and fixed safe error cause (for example `agenda_context_overflow` means the complete input exceeded the local guard). Its labels contain allowlisted technical values only. Starting a new attempt retains the last completed failure cause; a completed successful synchronization clears it to `none`. Paused and dry-run attempts do not replace the completed synchronization. Stale, invalid or unavailable exports show `unknown`. Older exports without completed-run fields also show `unknown`; agenda/preview history is not used to infer the cause. The informational chart shows consecutive failures and rolling 24-hour counts from retained legacy Codex watchdog evidence, when available. It has no alarms. Starts and outcomes use their own timestamps, so the counts can differ at a window boundary. Absent retry evidence in older exports appears as a gap. Alert-bearing charts keep stable labels: Netdata label changes otherwise delete and recreate their alerts, losing the critical-to-clear transition. Notifications use static descriptions pointing to the diagnostics chart; exact current cause text is available there rather than embedded in the email. Alarm metrics, thresholds and repeats remain unchanged.

The exact Calendar binding is verified against the Google API. Ordinary sync is blocked if the binding or rights cannot be verified. No ambiguous Calendar mutation is retried automatically: uncertain operations are reconciled by read-only evidence. The planner’s bounded inference retries are separate from Calendar operations.

Retained Codex diagnostics remain readable as history. They do not prove execution through the current transport, and the candidate does not invoke Codex CLI or its connector. Current reporting uses bounded counts, stages, timings and fixed codes without content, tokens or account identifiers.

## Private data boundaries

| Data | Where it goes in a real instance |
| --- | --- |
| Librus login/password | Protected local credentials file and Librus authentication endpoints |
| Message subject/body/sender | Private SQLite; only the explicitly approved local projection can go to the configured planner |
| Relevant cached events | Private SQLite; verified Calendar reads and approved planner projection only |
| Selected event title/details/source quote | Configured Google Calendar through REST, only after the gates and only for the bound calendar |
| Technical aggregate health | Local monitoring JSON and optional Netdata collector |
| SQLite backups | Private host backup files; protect storage and any offsite copies |

Production credentials, tokens, SQLite state, backups, logs, runtime evidence, real messages and private screenshots do not belong in this repository. Examples use reserved synthetic domains. The public screenshots contain only newly authored fictional data. The demo reads no existing home configuration, binds to loopback and uses temporary state.

The UI trusts a local Tailscale Serve proxy, an exact hostname and one configured login identity. It is not a general public multi-user service. A public reverse proxy that supplies forged identity headers invalidates that trust boundary. Keep access private, configure ACLs and protect the host.

## Project status

This is an unofficial personal proof of concept, independently maintained and unaffiliated with Librus, Google or OpenAI. Librus endpoints are undocumented and may change; the candidate requires access to a supported model and a separately verified Google OAuth grant. The public source is a configurable edition, not a backup or exact copy of private production deployment state.

Attachments are flagged for inspection in Librus; their contents are not analyzed. The full timetable, grades and school workflows beyond supported source types remain outside this integration. Automated tests and synthetic screenshots cover defined behavior; they do not establish live service compatibility, deployment success, perfect analysis or calendar accuracy. The detailed [application contract](../app/CONTRACT.md) documents state and maintenance rules.

Passing local tests does not establish event parity or deployment readiness. The owner signs into Google personally; the app verifies the account and asks the owner to choose and confirm the exact calendar. Live acceptance uses only the approved calendar owned by the test account until shared-writer permissions and the owner’s view are independently verified. Keep the test calendar, fictional input, credentials and dev state separate; the panel requires proven Tailscale and untrusted-local-account isolation. This is not authorization for production, new charges or egress of real school data. Local projection is not anonymization. Frozen replay parity is a separate gate; the comparison tool does not produce replay observations.

## Review before public sharing

Run `python scripts/check_public_tree.py --working-tree --all-history` before publication. It checks the working/staged tree and all locally reachable Git history and metadata; ignored untracked runtime files are excluded, while tracked/history content is still checked. An optional external JSON file `{"patterns": ["literal private pattern"]}` can be passed with `--denylist` or `PUBLIC_TREE_DENYLIST`. Keep that private denylist outside the repository. The scanner is not exhaustive proof of secret or personal-data absence: manually review source, history, image pixels and metadata as well.

## Sources and one agenda

One tool-free `gpt-6.1-sol/high` task receives full new/changed message, announcement and school-calendar texts, affected human/Calendar context, a compact catalog of all sources, and the whole agenda with current Calendar state, decisions and offers. It returns `create`, `link`, `update`, `review` or `ignore`. The application validates the plan, assigns stable IDs and uses the existing durable writer. Sources describing the same obligation can support one action. Substitutions remain informational; attachment, image, PDF, OCR and external-link contents are excluded.

Changed sources, Calendar edits, decisions or planner policy invalidate reuse. Unchanged runs, including the next day, skip inference and still reconcile operations and check health. Processed ignored history is not reanalyzed. An additive source-version ledger tracks content hash, deletion, retention and body availability; selected sources must be explicitly handled before their checkpoint commits with local materialization. Catalog-only or context-only sources cannot authorize a new automatic create. Successful own writes advance content and authority baselines together. The complete UTF-8 request has a 320,000-byte operational input limit, not a provider token-capacity estimate. Overflow fails visibly before calling the model and preserves measured bytes, limit and section sizes in technical diagnostics; nothing is silently truncated or paged. Existing event/proposal/group IDs, ownership, approvals, edited hours, rejections and journals remain in the same SQLite database. Uncertain changes and cancellations require review; a missing source or plan item never authorizes deletion.

`multi_source_mode` is a legacy compatibility setting with no effect on the active engine. `/sources` shows supporting sources and one shared action; `/preview` shows the latest whole-agenda preview, its stored-source collection time and proposed changes. Preview creates no active proposals, decisions, operations or Calendar writes. It reads fresh Calendar state but does not refresh Librus sources. A saved preview is not proof of current freshness. See [operation and upgrade](setup.md#single-agenda-operation).

Monitoring reads `agenda_engine` to interpret current source queues and exports only fixed outcomes, error codes and aggregate counts. Legacy databases remain readable without migration.
