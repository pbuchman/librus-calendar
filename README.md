# Librus Calendar

A private school inbox that turns messages, announcements and school-calendar entries from **Librus Synergia** into Google Calendar events and reminders. A parent should be able to plan the day from Calendar alone. The Polish web panel shows sources, decisions, and the outcome of each sync.

**[Dokumentacja po polsku](docs/README.md)** · [Product examples](docs/product.md) · [Development](docs/development.md) · [Offline tests and demo](docs/testing.md) · [Running an instance](docs/operations.md)

## What needs a decision?

The planetarium trip on 8 March is already in the demo calendar (**W kalendarzu**). The top of the agenda shows two of four pending decisions. You can choose a first aid session (**Wybierz termin**) and decide whether to add the robotics workshop (**Otwórz decyzję**). The other two decisions cover separate theatre sessions later in March.

![Top of the Polish demo agenda showing three calendar entries and two of four pending decisions](docs/assets/agenda.png)

[Follow the school message from inbox to calendar in the screenshot guide](docs/testing.md#demo-na-ekranach).

## Try the offline demo

Use Python 3.12 from the repository root. See the [environment guide](docs/development.md) for macOS and alternative interpreter paths.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python scripts/ui_fixture.py
```

Open [the demo](http://127.0.0.1:8795). It uses fictional school messages, a fixed clock and a temporary database. No accounts or API keys are needed. Stop it with Ctrl+C to discard the demo state.

## Before connecting real accounts

This unofficial project uses undocumented Librus interfaces. A real sync can mark messages as read, send school text to the configured AI provider and incur charges. Even a dry run can contact Google and the planner. Keep credentials, database files and real examples outside Git. Review the [architecture and privacy boundaries](docs/architecture.md) and [operating procedures](docs/operations.md) first.

[Agent instructions](AGENTS.md) · [MIT license](LICENSE)
