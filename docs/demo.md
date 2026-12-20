# Offline demo and screenshots

[Polski](demo.pl.md) · [README](../README.md)

Run `scripts/ui_fixture.py` with the project's virtual-environment Python and open `http://127.0.0.1:8795`. Use `--port 8796` if needed. The server binds only to loopback, builds fresh temporary SQLite state and deletes it on exit. It supplies literal configuration and an explicit fixed clock, ignoring private/home configuration and account environment overrides. No Librus client, Codex model, Google Calendar connection, systemd sync or external write is initialized.

All teacher names, messages and analysis results are synthetic. The default scenario clock is **6 March 2030, 10:15 Europe/Warsaw**. The displayed success, event snapshots, source quotes and provenance are fixtures, not live service evidence. Every screenshot visibly says **“Demo — dane fikcyjne / fictional data”**.

| Screenshot | Source |
| --- | --- |
| `assets/inbox.png` | Actual app inbox, seven newly authored fictional messages |
| `assets/message-detail.png` | Actual app detail and synthetic recognized planetarium event |
| `assets/extracurricular-review.png` | Actual app choice card for one optional first-aid offer, including a past disabled date |
| `assets/calendar-week.png` | Separate local HTML illustration from the same fixture; **not an app calendar feature or a Google Calendar screenshot** |

The calendar illustration contains the school trip, parent meeting and all-day consent deadline. Robotics remains unapproved and is absent. Approving its proposal only changes temporary SQLite state; the demo's sync callback is a no-op.

## Try one offer with alternative dates

Open `/review` or `/messages/demo-training-choice`. The fictional first-aid offer has three dates, including one past date that remains visible and disabled. None is selected by default. Select one future date and use **Dodaj wybrany termin** to queue only that choice; the card then shows the chosen date and closes all other options. **Odrzuć całą ofertę** rejects every option without needing a date selection. Completed offers leave the review queue; the selected or rejected state remains visible in source-message detail. The navigation badge counts one open offer rather than each alternative. If the chosen date later needs review after a write conflict, only that chosen date returns to the queue with guarded approval/rejection controls; the other dates stay closed. Ambiguous replacement proposals after an earlier offer decision show source context and allow rejection, with approval blocked. Refreshing preserves the decision for that demo process; restarting resets all fictional state.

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

## Check the agenda and sync history

Run `.venv/bin/python scripts/ui_fixture.py --port 8796 --scenario audit` and open the [local demo](http://127.0.0.1:8796). Follow the nearest entry to its source and back. In **Decyzje**, edit a time and try leaving the form. Stop your demo process with Ctrl+C before changing scenarios.

| Scenario | What to try |
| --- | --- |
| `default` | Messages, the saved plan preview and a first-aid offer with three dates. |
| `audit` | 52 materials, six confirmed entries, five actions in four decision cards and one undated case. |
| `empty` | An empty agenda, no preview and 24 successful attempts with no changes. |
| `failure` | An outage, recovery, an unknown write outcome and a conflict after choosing a date in “Pracownia A”. |
| `history` | A second page of decisions, history ranges, the clock change and a manual attempt after a missing scheduled run. |

In every scenario except `default`, **Sprawdź teraz** advances the demo clock by one second and runs a local sync with a fake calendar. Pause writes to see which effects wait for resumption. Closing the process discards changes.

Run all five checks with output outside the repository.

```sh
QA="$(mktemp -d)"
npm install --prefix "$QA/tools" playwright
"$QA/tools/node_modules/.bin/playwright" install chromium
for variant in default audit empty failure history; do
  .venv/bin/python scripts/render_demo.py --port 8796 --scenario "$variant" \
    --playwright-module "$QA/tools/node_modules/playwright" \
    --output "$QA/$variant/images" --qa-output "$QA/$variant/proof" || exit 1
done
```

To use an existing Chrome installation, skip the Chromium download and add `--browser-executable "/path/to/Chrome"` to the renderer command. Find screenshots and reports under `$QA/<scenario>/proof`. The renderer checks focus, contrast, hit targets, list navigation and decision replay. It blocks requests to external services. The Google calendar picker uses the real template with synthetic data. Run `.venv/bin/python -m unittest discover -s tests -p test_google_picker_web.py` for separate form tests with a fake provider. These checks require no account and leave live service behavior and physical device testing unverified.
