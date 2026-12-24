# Librus Calendar

A private school inbox that turns messages, announcements and school-calendar entries from **Librus Synergia** into Google Calendar events and reminders. A parent should be able to plan the day from Calendar alone. The Polish web panel shows sources, decisions, and the outcome of each sync.

**[Dokumentacja po polsku](docs/README.md)** · [Product examples](docs/product.md) · [Development](docs/development.md) · [Offline tests and demo](docs/testing.md) · [Running an instance](docs/operations.md)

## Try the offline demo

Use Python 3.12 from the repository root. See the [environment guide](docs/development.md) for macOS and alternative interpreter paths.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python scripts/ui_fixture.py
```

Open [the demo](http://127.0.0.1:8795). It uses fictional school messages, a fixed clock and a temporary database. No accounts or API keys are needed. Stop it with Ctrl+C to discard the demo state.

![Example of a fictional school inbox in the Polish interface](docs/assets/inbox.png)

*Earlier demo data. The screenshots illustrate the interface. Use the running fixture for current behavior.*

## Before connecting real accounts

This unofficial project uses undocumented Librus interfaces. A real sync can mark messages as read, send school text to the configured AI provider and incur charges. Even a dry run can contact Google and the planner. Keep credentials, database files and real examples outside Git. Review the [architecture and privacy boundaries](docs/architecture.md) and [operating procedures](docs/operations.md) first.

[Agent instructions](AGENTS.md) · [MIT license](LICENSE)
