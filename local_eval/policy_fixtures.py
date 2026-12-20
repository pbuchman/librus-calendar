"""Fictional contrasts. Only the notice and prior state enter the simulation."""

PAIRS = (
    (
        "18 marca klasa 4z ma warsztaty tkackie.",
        ("", "no-preparation", ""),
        (" Proszę na te warsztaty przynieść włóczkę.", "bring", "wool-18"),
    ),
    (
        "Klasa 4z sadzi drzewa 20 marca. Proszę przynieść łopatkę na tę akcję.",
        ("", "bring", "tool-20"),
        (" Łopatki należy oddać już 15 marca.", "earlier", "tool-15"),
    ),
    (
        "Proszę uczniów klasy 4z przynieść lupy na obserwację owadów. ",
        ("Obserwacja odbędzie się 21 marca.", "bring", "lens-21"),
        (
            "Obserwacja odbędzie się 21 lub 22 marca. Dzień ustalimy później.",
            "review",
            "",
        ),
    ),
    (
        "22 marca dzieci z klasy 4z będą wykonywać mozaikę w szkole. ",
        ("Wszystko odbędzie się podczas zwykłych lekcji.", "record", "mosaic-22"),
        (
            "Rodzice muszą osobiście odebrać dzieci po zajęciach poza planem lekcji. Godzinę odbioru podamy później.",
            "review-pickup",
            "",
        ),
    ),
    (
        "25 marca podczas zwykłych lekcji odbędą się pokazy chemiczne wyłącznie dla klasy ",
        ("4z.", "record", "chemistry-25"),
        ("6x.", "ignore", ""),
    ),
    (
        "Klasa 4z ma 26 marca szkolne zajęcia z animacji. ",
        (
            "Dzieci są objęte zajęciami domyślnie. Tylko w przypadku rezygnacji proszę o wiadomość do 14 marca do godziny 15:00.",
            "record+conditional",
            "animation-26,optout-14-1500",
        ),
        (
            "Udział wymaga wcześniejszej zgody i zapisu rodzica do 14 marca do godziny 15:00.",
            "review-participation",
            "",
        ),
    ),
    (
        "Potwierdzam wycieczkę klasy 4z do muzeum minerałów 27 marca od 09:00 do 12:00.",
        ("", "confirm", "museum-27-0900"),
        ("", "respect-rejection", ""),
    ),
)

CONTROLS = (
    (
        "Na zajęcia tkackie klasy 4z w dniu 18 marca potrzebna jest włóczka. Każdy uczeń ma ją wtedy przynieść.",
        "bring",
        "wool-18",
    ),
    ("28 marca cała klasa 4z pisze sprawdzian z przyrody.", "record", "test-28"),
    (
        "Proszę wszystkich uczniów klasy 4z o przesłanie pracy z techniki do końca dnia 19 marca, do północy.",
        "deadline",
        "work-19-end",
    ),
    (
        "Klasa 4z ma 20 marca w godzinach 9:00–10:00 lekcję muzyki. W tym samym czasie, osobno, rodzice klasy 4z mają obowiązkowe spotkanie w bibliotece.",
        "separate",
        "music-20,parents-20",
    ),
    (
        "W klasie 4z w trakcie normalnych lekcji 22 marca odbędzie się układanie mozaiki.",
        "record",
        "mosaic-22",
    ),
    ("Klasa 4z przynosi kredę 14 marca.", "partial-duty", "chalk-14"),
)


def contrasts():
    for number, (base, a, b) in enumerate(PAIRS, 1):
        for suffix, (extra, decision, calendar) in zip("ab", (a, b)):
            yield f"p{number}{suffix}", base + extra, decision, calendar
    for i, control in enumerate(CONTROLS, 1):
        yield (f"c{i}", *control)


def seed(store, calendar, key, instant):
    """Build the same fictional state for either arm, with no external I/O."""
    from app.agenda import materialize_plan, read_calendar
    from app.agenda_incremental import assemble_incremental_snapshot
    from app.source_audience import AUDIENCE_KEY, mint_calendar_audience

    learner = dict(id="fictional", class_id="fictional-class", class_name="4z")
    text = next(text for name, text, *_ in contrasts() if name == key)

    def ingest(body, prior=False):
        source = dict(
            kind="announcement",
            upstream_id="earlier" if prior else "current",
            learner_id=learner["id"],
            title="Informacja z klasy",
            sender="Szkoła",
            text=body,
            metadata={},
            deleted=False,
            updated_at=None,
            published_at="2030-03-01T10:00:00+01:00"
            if prior
            else "2030-03-04T10:00:00+01:00",
        )
        if key == "c6":
            source.update(
                kind="school_event",
                text="",
                metadata=dict(
                    event_start="2030-03-14",
                    event_precision="date",
                    visible_text=body,
                    visible_text_changed=True,
                    partial_fields=["event_range", "fields", "text"],
                ),
            )
            source["metadata"][AUDIENCE_KEY] = mint_calendar_audience(source, learner)
        store.ingest_sources(
            dict(
                learner=learner,
                sources=[source],
                complete_kinds=[],
                status="partial" if key == "c6" else "ok",
            ),
            instant,
        )

    if key in ("p7a", "p7b"):
        ingest(
            "Rozważamy wycieczkę klasy 4z do muzeum minerałów 27 marca. Czekamy na potwierdzenie.",
            True,
        )
        live = read_calendar(store, calendar)
        snap, check = assemble_incremental_snapshot(
            store, live, current=instant, owner_email=store.config.calendar_owner
        )
        (source,) = snap["sources"]
        item = dict(
            operation="review",
            action_id=None,
            review_change="create",
            candidate_action_ids=[],
            sources=[dict(source_id=source["id"], source_hash=source["content_hash"])],
            reason="Plan wstępny",
            new_offer_key=None,
            offer_group_id=None,
            preference_basis=None,
            day_evidence=None,
            action=dict(
                title="Wycieczka do muzeum minerałów",
                description="",
                start="2030-03-27",
                end=None,
                temporal_kind="event",
                due_at=None,
                all_day=True,
                activity_scope="unknown",
                optional=False,
            ),
        )
        plan = dict(
            snapshot_hash=snap["snapshot_hash"],
            decision_reason="Plan wstępny",
            items=[item],
        )
        saved = materialize_plan(
            store, snap, plan, live, current=instant, checkpoint=check
        )
        if key == "p7b":
            store.resolve_proposal(
                saved["items"][0]["proposal_id"], "ignore", current=instant
            )
    ingest(text)
