# Offline demo and screenshots

[Polski](demo.pl.md) · [README](../README.md)

Follow the [local setup](../README.md#try-it-locally), then open `http://127.0.0.1:8795`. If that port is in use, pass `--port 8796` to `scripts/ui_fixture.py` and open `http://127.0.0.1:8796` instead. The server binds only to loopback, builds fresh temporary SQLite state and deletes it on exit. It supplies literal configuration and an explicit fixed clock, ignoring private/home configuration and account environment overrides. It does not initialize Librus, Google Calendar or model clients, launch the systemd worker, or write to an external calendar.

All teacher names, messages and analysis results are synthetic. The clock is **6 March 2030, 10:15 Europe/Warsaw**. The displayed success, event snapshots, source quotes and provenance are fixtures, not live service evidence. Every screenshot visibly says **“Demo — dane fikcyjne / fictional data”**.

| Screenshot | Source |
| --- | --- |
| `assets/inbox.png` | Actual app inbox, seven newly authored fictional messages |
| `assets/message-detail.png` | Actual app detail and synthetic recognized planetarium event |
| `assets/extracurricular-review.png` | Actual app choice card for one optional first-aid offer, including a past disabled date |
| `assets/calendar-week.png` | Separate local HTML illustration from the same fixture; **not an app calendar feature or a Google Calendar screenshot** |

The calendar illustration contains the school trip, parent meeting and all-day consent deadline. Robotics remains unapproved and is absent. Approving its proposal only changes temporary SQLite state; the demo's sync callback is a no-op.

## Try one offer with alternative dates

Open `/messages/demo-training-choice` in the local demo. The first-aid offer shows 5 March as expired and offers 9 and 12 March with neither preselected. Choose one future date and click **Dodaj wybrany termin** (Add selected date). The card labels it **Wybrany · Czeka na zapis** (Selected · Pending write) and closes the other options. To try rejecting the offer, restart the demo and use **Odrzuć całą ofertę** (Reject entire offer) without selecting a date.

An open offer counts once in the `/review` queue. After the decision, find it in the source message. Refreshing preserves the decision. Restarting resets the fictional state. The demo saves the choice to temporary SQLite state and leaves Calendar writes disabled.

### What happens with a connected calendar?

A real sync prepares a separate durable operation for the approved choice. With writes enabled, the worker can submit it. If the request may have been accepted but cannot be verified, the journal retains the operation as uncertain. A later sync checks the calendar by reading. A matching app-owned event confirms the write. An absent event does not authorize another create request. If the selected date is sent back for conflict review, the other dates stay closed. Ambiguous replacements after a decision can be rejected but not approved. See [write safety](architecture.md#decisions-and-write-safety) and the [synthetic worker restart test](../tests/test_direct_worker.py#L237-L251).

The separate message `/messages/demo-training-series` contains two meetings of a recurring theatre course. Both remain ordinary independent proposals; a series is not a choice of alternative dates. Existing optional robotics remains an ordinary participation approval. The expanded fixture has eight newly authored fictional messages, including a retained rejected club invitation. The existing screenshots were captured with the earlier seven-message fixture.

The read-only `/api/proposals` remains available with its existing limit. `/api/proposal-groups` supplies complete offer membership independently of that limit. Group decisions use `POST /api/proposal-groups/{id}/decision` with `decision=select|reject`, `proposal_id` for selection, `expected_revision`, the same-origin header and the CSRF cookie/form token. Individual proposal decisions cannot bypass the one-choice rule. Source changes, a stale revision, past dates or a conflicting closed decision are rejected by the store.

## Reproduce the four images

Install Node.js and Playwright in a separate development dependency directory, or use an existing installation. The renderer accepts an explicit module path; it adds no browser dependency to production Python requirements.

```sh
mkdir -p /tmp/librus-demo-browser
npm install --prefix /tmp/librus-demo-browser playwright
/tmp/librus-demo-browser/node_modules/.bin/playwright install chromium
.venv/bin/python scripts/render_demo.py --playwright-module /tmp/librus-demo-browser/node_modules/playwright
```

If using an existing Chrome/Chromium installation, pass `--browser-executable /absolute/path/to/browser` instead of downloading a browser. `--node /absolute/path/to/node` selects a Node runtime. `--output DIRECTORY` overrides the four-image destination, whose default is `docs/assets`. `--qa-output DIRECTORY` selects a separate directory for the mobile screenshot and JSON check summary; by default these remain outside the repository in the temporary directory.

The renderer starts the isolated demo, checks the actual page title, content and banner, captures desktop screens at 1440×1080, approves the standalone robotics proposal, checks the complete alternative offer with no default and a past disabled date, selects one future option and verifies the closed state in message detail, pauses writes, requests a no-op sync, and checks message navigation at 390×844. It blocks non-loopback browser requests and fails if any are attempted or browser errors occur. It then renders the standalone calendar illustration. Image pixels may vary slightly across browser/font versions; fixture values and the clock are fixed.

Isolation tests:

```sh
.venv/bin/python -m unittest discover -s tests -p test_demo.py -v
```

They verify no home/config discovery or real client initialization, repeatable message/proposal/event state, fixed synchronization timestamps, and exclusion of the unapproved extracurricular event from the illustration. This validates the offline fixture and UI flow; live account/model/calendar compatibility requires separate checks.

## Source and agenda views

`/sources` filters fictional messages, announcements and school-calendar entries and links to one action with all supporting sources. `/preview` shows one seeded whole-agenda plan: a new optional reminder, one trip supported by three sources and a preserved rejection. It labels the stored source-collection time and warns that current freshness needs a new sync check. No approval/activation form or model call runs on this page. Attachments are labeled unread and never fetched. The fixture tests UI presentation and local decisions; it does not establish live provider, source collection or production behavior.
