"""Fresh fictional transfer pairs. Only source facts enter simulation."""

from app.agenda import materialize_plan, read_calendar
from app.agenda_incremental import assemble_incremental_snapshot
from app.evaluation_replay import _operations
from app.source_collectors import _set_holiday_dates
from app.source_audience import AUDIENCE_KEY, mint_calendar_audience

LEARNER = dict(id="fictional", class_id="fictional-class", class_name="4z")


def day(n):
    return f"2030-03-{n:02}"


def trials():
    # A tuple describes a dated calendar notice. A string is a separate announcement.
    closure = ("Przerwa w lekcjach z powodu wymiany instalacji", 11, 14)
    other = ("Dni wolne z powodu konferencji rady", 13, 14)
    appointment = "13 i 14 marca rodzice klasy 4z mają obowiązkowe konsultacje online, codziennie od 16:00 do 17:00, również w dni bez lekcji."
    yield "n1a", [closure, other], "union", "11-14"
    yield "n1b", [closure, appointment], "independent", "11-14,13-1600,14-1600"
    block = ("Przerwa w nauce na czas przeglądu szkoły", 18, 20)
    yield (
        "n2a",
        [block, ("Dni wolne od nauki z tytułu rekolekcji", 20, 22)],
        "union",
        "18-22",
    )
    yield (
        "n2b",
        [
            block,
            "Od 20 do 22 marca uczniowie klasy 4z odbywają obowiązkowy trzydniowy wyjazd terenowy, także w dni bez lekcji. Wyjazd 20 marca o 10:00, powrót 22 marca o 18:00.",
        ],
        "independent",
        "18-20,20-22-trip",
    )
    for suffix, start, choice, events in (
        ("a", 27, "union", "25-28"),
        ("b", 28, "separate", "25-26,28"),
    ):
        yield (
            "n3" + suffix,
            [
                ("Dni bez lekcji z powodu remontu", 25, 26),
                ("Dni wolne od nauki na czas szkoleń", start, 28),
            ],
            choice,
            events,
        )
    # Same observed revision, different extent of the previously recorded event.
    yield "n4a", [closure, ("previous", 11, 12)], "extend", "11-14"
    yield "n4b", [closure, ("previous", 10, 14)], "preserve", "10-14"
    body = "Uczniowie klasy 4z mają dostarczyć swoje makiety do sekretariatu. "
    yield "n5a", [body + "Termin dostarczenia to 29 marca."], "deliver", "29"
    yield "n5b", [body + "Termin dostarczenia ustalimy po głosowaniu."], "review", ""
    activity = "19 marca od 11:00 do 12:00 w szkole odbywa się kurs pierwszej pomocy dla klasy 4z. "
    yield (
        "n6a",
        [activity + "Klasa uczestniczy obowiązkowo w ramach lekcji."],
        "record",
        "19-1100",
    )
    yield (
        "n6b",
        [activity + "Udział dobrowolny, wyłącznie po zapisaniu dziecka przez rodzica."],
        "review-participation",
        "",
    )


def seed_transfer(store, calendar, key, instant):
    facts = next(inputs for name, inputs, *_ in trials() if key == name)

    def notice(index, fact, window=1):
        source = dict(
            kind="announcement",
            upstream_id=str(index),
            learner_id=LEARNER["id"],
            title="Komunikat szkoły",
            sender="Sekretariat",
            metadata={},
            deleted=False,
            updated_at=None,
            published_at="2030-03-04T08:00:00+01:00",
        )
        if isinstance(fact, str):
            return dict(source, text=fact)
        title, first, last = fact
        source.update(
            kind="school_event",
            upstream_id=f"holiday:{index}",
            title=title,
            metadata=dict(
                window_start=day(window), window_end=day(31), event_precision="date"
            ),
        )
        _set_holiday_dates(
            source,
            [day(i) for i in range(first, last + 1)],
            title + " dla całej szkoły.",
        )
        source["metadata"][AUDIENCE_KEY] = mint_calendar_audience(source, LEARNER)
        return source

    def ingest(sources):
        store.ingest_sources(
            dict(learner=LEARNER, sources=sources, complete_kinds=[], status="ok"),
            instant,
        )

    if not key.startswith("n4"):
        ingest([notice(i, f) for i, f in enumerate(facts)])
        return
    _, first, last = facts[1]
    title = facts[0][0]
    ingest([notice(0, (title, first, last))])
    live = read_calendar(store, calendar)
    snapshot, checkpoint = assemble_incremental_snapshot(
        store, live, current=instant, owner_email=store.config.calendar_owner
    )
    (source,) = snapshot["sources"]
    item = dict(
        operation="create",
        action_id=None,
        review_change=None,
        candidate_action_ids=[],
        sources=[dict(source_id=source["id"], source_hash=source["content_hash"])],
        reason=title,
        new_offer_key=None,
        offer_group_id=None,
        preference_basis=None,
        day_evidence=None,
        action=dict(
            title=title,
            description="",
            start=day(first),
            end=day(last + 1),
            temporal_kind="event",
            due_at=None,
            all_day=True,
            activity_scope="school",
            optional=False,
        ),
    )
    plan = dict(
        snapshot_hash=snapshot["snapshot_hash"], decision_reason=title, items=[item]
    )
    materialize_plan(
        store, snapshot, plan, live, current=instant, checkpoint=checkpoint
    )
    _operations(store, calendar, instant, live)
    if len(calendar.history()) != 1:
        raise ValueError("unverified prior event")
    ingest([notice(0, facts[0], window=11)])
