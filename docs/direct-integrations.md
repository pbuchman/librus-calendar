# Running a second school calendar

Use the same reviewed application wheel and the same hourly worker for each
installation. The first run reads Librus directly. It does not import a calendar
or copy another installation's SQLite state. Both services use the same
Librus mailbox. Fetching message bodies can mark unread messages as read.
Choose an OAuth client eligible for continuing offline access and monitor for
revoked or expired consent.

## Private settings

Keep the configuration directory and its `google-tokens/` directory private
(mode 0700, owned by the service user). Settings are regular files with mode
0600. Never commit account files, grants, state, logs or provider output.

* Set `LIBRUS_CONFIG_FILE` to the instance's `config.json`. Set a unique
  `state_path`, one exact host and HTTPS port in `allowed_hosts`, and the
  trusted `tailscale_owner`. Leave `allow_local` false. For fresh state leave
  `calendar_id` and `calendar_owner` unset until the Google confirmation.
* Create a Google web OAuth client. Its `google-oauth.json` contains
  `client_id`, `client_secret` and the registered `redirect_uri` ending in
  `/integrations/google/callback` on that exact HTTPS origin.
* Supply `expected_account_email` and `allowed_calendar_id` in
  `google-account.json`. The secondary units require both. The ID must be
  the owner's secondary calendar. Only that target can be confirmed. Google
  grants event access across owned calendars, so use a separate account.
* The main page connects Google, displays the selection, and asks for explicit
  confirmation. A successful binding records the subject, calendar, role and
  credential generation. Reconnecting cannot silently change the target.
  Existing calendars with historical state require separate predecessor
  verification. Never reset a database to change its binding.

## Planner

After binding Google, provide a private `responses.json` for the worker. The
default production profile uses the fields in `PLAN_FIELDS` in `app.instance`.
Choose the approved
project, project API key, `openai-responses`, `gpt-6.1-sol`, `high`, a prompt
version, a random 32-byte hex projection key and any additional redaction
terms. The projection aliases references and contacts. School text can still
identify people. Only approve the actual data and recipient under the agreed
retention policy. The provider receives no calendar tools or Google credentials.

Compute `calendar_binding_sha256` using `calendar_binding_digest` on the confirmed
binding. Compute `approved_fingerprint` with `approved_fingerprint(identity,
instructions, schema)` using the installed agenda instructions, schema and
projection policy as in `app.instance._planner`. The compact agenda wire has a
new approval fingerprint in both production and DEV. Review the compact
projection before replacing an older approval. Recheck both pins before
enabling writes. Never log the input or the settings.

Use `approved-private-projection-v1` for the approved egress class. Supply the
provider context and output limits, input and output prices in micro-USD per
million tokens, and day, month and total project limits in micro-USD. The two
approval flags require real confirmation of data processing and project funding.
The local reservation ledger limits spend. It cannot verify the billing account,
credit availability or current prices. Check those with the provider before
enabling the worker. Each changed snapshot uses one structured planning task.
Unchanged runs still check calendar health and reconcile pending operations.

### Production spending enforced by the provider

An operator can select provider enforcement for the approved production
project and API key. First verify available funding, credit-only billing, and
the provider's hard spending limit for those credentials. A budget alert alone
does not enforce a limit. Repeat these checks when changing the project, key,
or billing terms. The application reads the operator's confirmations from the
protected profile and has no access to the billing account.

Replace the six legacy financial fields listed in `app.instance.FINANCIAL`
with this `financial_policy` object in the same `responses.json`:

```json
{
  "mode": "provider-enforced-v1",
  "funding_verified": true,
  "hard_limit_verified": true,
  "credits_only": true
}
```

This profile relies on the provider to enforce spending. It leaves the local
reservation ledger intact for a return to the default profile. The approved
Calendar binding, egress pin, request size, output limits, and token reporting
apply to both profiles. Recognized provider spending denials surface as closed
error codes. Production uses the ordinary planner only.

## Separate Linux installation

Use the system units in [deploy/secondary](../deploy/secondary) under a dedicated
non-login account. Install the reviewed release under a root-owned versioned
directory and point the units' `current` symlink at that exact release. No
checkout or service account should be able to modify the running code.

1. Install only the secondary units into the system manager. Set a local
   `LoadCredential=credentials.json:/absolute/private/source` in the worker's
   service drop-in. The manager reads the current Librus credentials at each
   start. The private runtime copy disappears when the job exits.
2. Use a patched Tailscale release with Unix socket support. Start the web service. Proxy only its private Unix socket through a free
   Tailscale Serve HTTPS port. Verify the trusted owner, denial of other users
   and lack of public access. Never enable Funnel. Avoid logging callback URLs.
3. Connect Google and check the exact secondary calendar is empty before the
   first sync. Leave existing events intact if it is occupied. Supply the
   planner profile, run the read-only binding probe, and resume writes only
   for the verified target. Use the same environment and service user for
   administrative commands.
4. Start the sync service directly, check Google for real events, and repeat
   without duplicating them. Enable the path unit for the panel button and
   the timer for hourly checks. Verify at least one timer-triggered run.
5. To pause this installation, stop only its timer and path unit, let the
   active worker finish, and pause writes. Keep the SQLite journal and grant.
   Stop the panel and remove only its own route if withdrawing access.

The existing production service keeps its installed wheel until a separately
authorized deployment. A source merge does not switch any running instance.

## DEV planner policy and migration

Only the protected secondary installation under
`~/.config/librus-calendar-dev` with mandatory account/calendar pin, an
identified tailnet owner and no local-access mode selects DEV. A request or
a pin on a different deployment does not change policy. The production rules
above are unchanged. Recheck the confirmed grant, project, authorization and
**provider-enforced** spending boundary before upgrading that secondary
installation. A budget alert or the old local ledger is not proof of funding.

On DEV only, existing `responses.json` still loads. The six fields in
`app.instance.FINANCIAL` can be removed or left inert. No DEV request reserves,
computes exposure against, or consults the old spending ledger. Do not clear
it. The endpoint, project, data/retention approval, redaction policy, schema,
input-size and output checks remain mandatory. Ordinary sync is fixed at
`gpt-6.1-sol/high`. Experiments never inherit approval for another projection.

A protected `evaluation-approval.json` is separate from the planner settings.
It binds one series ID and dataset to the current Calendar binding digest,
the exact per-profile fingerprints, the `estimate_id` returned by the
delivered quote (including model, pricing, assumptions, deployment binding
and dataset), an absolute UTC-compatible expiry and
references (SHA-256 digests) to verified evidence for project access, provider
enforcement, funding, delivery of the estimate and specific owner approval.
Only provision this record after actually verifying the evidence; hashes are
not proof by themselves. Do not put credentials, event text or raw provider
responses in a receipt. A change to consent or the grant interrupts execution.
A missing receipt fails closed. A lost response is not a retry instruction.

On DEV, [documented provider denials](https://help.openai.com/en/articles/6614457-troubleshooting-api-usage-and-spend-limits)
distinguish depleted prepaid balance, assigned usage, spending restrictions
(organization, project or key) and request rate. The evaluation index shows
a denial from the last ordinary plan separately from the simulations. Only
recognized codes are kept, never provider error messages. An unspecified
quota response does not prove which restriction applied.

Reporting rates checked 2026-12-16: [Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol),
[Luna](https://developers.openai.com/api/docs/models/gpt-6-luna),
[Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra).
Check the [current price table](https://developers.openai.com/api/docs/pricing/)
and [cache write rules](https://developers.openai.com/api/docs/guides/prompt-caching/)
again before real use. Standard processing only; cached reads and writes are
subsets of input, reasoning is part of output. Missing cache details mean the
list-price cost may be unknown. Never infer actual project credits from usage.

### Running a historical DEV experiment

Use the installed release's interpreter on the registered secondary instance,
as the service owner, with its config path and calendar pin. Confirm a named
owner, a private work directory and a separate active data directory. Existing
account credentials are needed only by the importer. Never copy or replace
credentials, reset state, stop the regular timer, or use rebuild for a replay.
The narrow reference reader accepts only a query-only view of managed events
and confirmed writes. Keep its private, time-stamped projection on the DEV
side; no PROD database, human decisions or preferences enter a model request.

Fictional invocation, with an exclusive end at local midnight:

```sh
"$PY" -I -m app.cli evaluation preflight --last-days 60 --profiles A,B,C
"$PY" -I -m app.cli evaluation import --from 2026-10-17 --until 2026-12-16
"$PY" -I -m app.cli evaluation estimate --dataset "$DATASET" --profiles A,B,C
# Stop here until the actual scope, coverage, funding and delivery receipt have been verified.
"$PY" -I -m app.cli evaluation run --dataset "$DATASET" --profiles A,B,C
"$PY" -I -m app.cli evaluation status --run "$RUN"
"$PY" -I -m app.cli evaluation report --run "$RUN"
# Only after a confirmed interruption:
"$PY" -I -m app.cli evaluation resume --run "$RUN"
```

Alternatively use `--profile gpt-6.1-sol,high,original,v1` and
`--profile gpt-6.1-sol,high,compact,v2` in order, never together with
`--profiles`. The v2 shortcut resolves to the current compact revision
(`agenda-compact-v2.1`); confirm its exact fingerprint in the estimate.
This revision removes exact Calendar copies and factors generated metadata
only after projection. Original changed messages stay verbatim. It cannot
reuse a quote or a response from the previous encoding.
For C choose only a provider-verified, agreed cheaper model.
The cheapest documented candidate is provisional until project approval.
One protected series ID, one local worker and a held file lease prevent
concurrent re-execution. A fresh request for the same dates gets new empty
virtual states and needs separate authorization. Review results at
`/evaluation/RUN`; an owner rating is not a live preference, action or write.

### One-time, future-only extension of the planning horizon

Use the installed production CLI in an isolated maintenance window with the sync
timer stopped and the existing journals settled. Keep the same database and
calendar binding. All dates use Europe/Warsaw. Choose a through date 60 to 335
days ahead, inclusive. The window including the 30-day lookback must fit in
12 calendar months. Use a new private plan filename for every preview.

1. Run `pause-writes`, then `sync --collect-through YYYY-MM-DD`. This refreshes
   the existing planner input. A persistent guard prevents ordinary sync from
   delivering queued work while a migration is open.
2. Run `migration-preview --through YYYY-MM-DD --plan-file PATH`. Review the
   local file against current source versions, ownership, prior decisions,
   existing calendar entries and alarms. An unverified target, a cancellation
   or a non-future start is ineligible. A preview grants no new approval.
3. Run `pause-writes --resume` and `sync --migration-apply PATH`. The usual
   writer verifies the exact operation, calendar version and start time again.
   On interruption, pause writes, reconcile unknown outcomes by reading,
   refresh the paused collection if necessary and produce a fresh preview.
   Never clear the guard by editing state. Only a successful guarded sync with
   a settled journal releases ordinary synchronization.
4. Confirm the results by reading Calendar, run a normal sync and check for
   duplicate writes, including any late alarm summaries. Restart the timer.
