"""Synthetic inputs and regression checks for the read-only local viewer."""

from collections import Counter
from contextlib import ExitStack, closing, contextmanager
from copy import deepcopy
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.core import digest
from local_eval import assessment, comparison, reference, results, stage9_review, timeline, web
from local_eval.frozen import load, publish
from local_eval.storage import connect


CUTOFF = "2032-09-06T09:00:00+00:00"
PUBLISHED = "2032-09-01T07:15:00+00:00"
ACTIVITY = "Fikcyjne warsztaty z ceramiki"
PAYLOAD = "Przynieś fartuch. <script>to jest treść źródła</script>\nDrugi wiersz."


def _rows():
    title_kinds = (
        (ACTIVITY, "message"), ("Ogłoszenie klubu szachowego", "announcement"),
        ("Dzień wolny", "school_event"), ("Dodatkowe zastępstwo", "substitution"),
    )
    rows = []
    for i in range(12):
        title, kind = title_kinds[i % len(title_kinds)]
        if i >= len(title_kinds):
            title += f" · {i + 1}"
        sid = f"{kind}:fixture-{i}"
        stamp = PUBLISHED.replace("09-01", f"09-0{1 + i % 4}")
        source = dict(
            id=sid, kind=kind, title=title, sender="Szkoła demonstracyjna",
            metadata={}, text=PAYLOAD if i == 0 else "Fikcyjna treść." if i % 5 else "",
            published_at=stamp if i % 5 else "", deleted=False,
        )
        rows.append(dict(
            sid=sid, key=digest(sid), signature=digest(source), source=source, version=1,
            visible=stamp, observed=stamp, kind=kind, origin="full", stub=False,
            precision="reconstructed" if i % 3 == 2 else "observed",
        ))
    return rows


def _pinned_fixture(root, rows):
    source_id = publish("sources", dict(cutoff=CUTOFF, rows=rows, school_year="2032-09-01"), root)
    versions = [dict(r, visible_at=r["visible"], fingerprint=r["signature"]) for r in rows]
    refs = [[rows[0]["sid"], rows[0]["signature"]]]
    decision = dict(stamp="2032-09-01T09:13:00+00:00", key="fixture-choice", decision="approve",
                    action=dict(title=ACTIVITY), verified=True, revision="fictional", sources=refs,
                    status="matched", effect="applied", recommendation="review")
    inputs_id = publish("inputs", dict(
        source_id=source_id, cutoff=CUTOFF, start="2032-09-01", versions=versions,
        choices=[decision], gaps=[dict(kind="message", reason="unknown_publication", source_id=rows[0]["sid"])],
    ), root)
    events = [dict(id="fixture-event", title=ACTIVITY, start="2032-09-03T10:00:00+02:00",
                   end="2032-09-03T12:00:00+02:00", state="active", sources=refs, changes=[],
                   created=PUBLISHED, updated=PUBLISHED)]
    operation = dict(id=events[0]["id"], at=decision["stamp"], action="create")
    events[0]["changes"] = [dict(events[0], **operation)]
    ref = dict(ids=[e["id"] for e in events], google=events, reference=dict(events=events, gaps=[]),
               operations=[operation], observed=CUTOFF, source_id=source_id)
    reference_id = publish("reference", ref, root)
    cohort = publish("baseline", dict(sources=source_id, inputs=inputs_id, reference=reference_id, cutoff=CUTOFF), root)
    return ref, refs, decision, cohort


def _sample_result(ref, refs, decision):
    stats = dict(dict.fromkeys(("sources", "events", "completed", "input_tokens", "output_tokens", "calls",
                                "unknown_calls", "cache_write_tokens", "seconds", "deferred_hours",
                                "unhandled", "reviews", "validation_errors", "cached_tokens"), 1),
                 status="complete", ticks=12, hours=12, instant=CUTOFF, model="model-testowy",
                 effort="high", known_usd="0.0000", start="2032-09-01", end=CUTOFF, reason="")
    event = dict(ref["google"][0], id="fixture-sol-event", end="2032-09-03T12:30:00+02:00")
    pending = dict(title="Fikcyjne zajęcia do decyzji", status="review", start="2032-09-04")
    return dict(stats=stats, events=[event], pending=[pending], history=[dict(
        stamp=CUTOFF, actions=[], new=[], calls=1, error="fictional-validation",
    )], observations=[dict(id=sid, content_hash=signature, stamp=PUBLISHED) for sid, signature in refs],
        decisions=[decision], interventions=1, repeated_interventions=0, offers=0)


def _stage9(root):
    folder = root / "stage9"
    folder.mkdir(mode=0o700)
    item = dict(at=CUTOFF, title=ACTIVITY, kind="wydarzenie", status="aktywne",
                description="Fikcyjna karta", sources=["1"])
    cases = {"1": dict(title=ACTIVITY, included=True, sources=["1"], checks=["Fikcyjna kontrola"],
                      outputs={"X": [item], "Y": [], "Z": []})}
    key = publish("cases", cases, folder)
    mapping = publish("mapping", dict(order={"1": dict(zip("XYZ", "ABC"))}), folder)
    grades = publish("grades-final", [dict(case="1", variant=x, grade="equivalent", reason="Fikcyjna ocena")
                                      for x in "XYZ"], folder)
    protocol = publish("protocol", dict(since="2032-09-01"), folder)
    probe = publish("probe", [dict(stamp=PUBLISHED, B=250, C=300)], folder)
    arms = {}
    for label, amount in zip("ABC", (600, 500, 300)):
        arms[label] = dict(
            usage=dict(input=amount, timeline=[dict(at=PUBLISHED, tokens=amount)], calls=1,
                       cached=0, output=15, usd="0.00"),
            quality="pass", full=dict(usd="0.00"), period=dict(active=1), questions=1,
            open=0, warmup=dict(input=0, usd="0.00"),
        )
    publish("comparison", dict(cases=key, mapping=mapping, grades=grades, pin=dict(protocol=protocol),
                               probe=probe, recommendation="A", pairs=dict(AB=[], AC=[], BC=[]), **arms), folder)
    blind = root / "blind" / "stage9"
    blind.mkdir(parents=True, mode=0o700)
    publish("cases", cases, blind)
    return folder.parent, blind.parent


@contextmanager
def viewer_fixture():
    """Use the real renderer and synthesize the read side of saved evaluations."""
    with TemporaryDirectory(prefix="librus-viewer-") as temporary, ExitStack() as stack:
        root = Path(temporary)
        rows = _rows()
        ref, refs, decision, cohort = _pinned_fixture(root, rows)
        with closing(connect(root)) as db:
            db.execute("INSERT INTO imports (source, stamp, summary) VALUES (?, ?, ?)",
                       ("full", PUBLISHED, '{"counts":{"message":3},"gaps":[]}'))
            db.commit()
        result = _sample_result(ref, refs, decision)
        stage9, blind = _stage9(root)
        pair = results.evaluate(result, ref)[0]

        def baseline(pin, query):
            fixture = query.get("fixture")
            if fixture == "absent":
                return dict(ready=False, stats=dict(status="absent"))
            if fixture == "running":
                return dict(ready=False, stats=dict(result["stats"], status="running", ticks=9))
            return dict(ready=True, stats=result["stats"], result_id="fixture-only",
                        **results.display_view(result, ref, pin["data"]["rows"], query))

        def stage8(query):
            fixture = query.get("fixture")
            if fixture in ("absent", "running"):
                return comparison.stages(dict(result["stats"], status=fixture, ticks=9))
            pairs = results.evaluate(result, ref)
            view_data = dict(rows=rows, prod=ref["google"], new=result, old=result,
                             pairs=pairs, oldpairs=deepcopy(pairs),
                             coverage=comparison.coverage(ref["google"], result["events"], rows))
            return comparison.view(view_data, query)

        def assessment_view(query):
            if query.get("fixture") == "absent":
                return dict(report=None)
            verdict = dict(behavior="ok", event="unknown", reason="Fikcyjna ocena terminu")
            case = dict(title=ACTIVITY, key=pair["key"], evidence="Fikcyjna obserwacja", recommendation="Sprawdź godzinę",
                        expected=dict(detail="Zachowaj termin"), prod=verdict, sol=verdict, rows=rows[:1],
                        history=["Zapisano przykładową obserwację"], rule="Fikcyjna reguła", regression="Przykładowy test",
                        related=[])
            scores = {a: {k: Counter([verdict[k]]) for k in ("behavior", "event")} for a in ("prod", "sol")}
            return dict(report=dict(revision=int(query.get("rev") or 2), reviewed_at=CUTOFF, cohort=cohort,
                                    result="fixture-only", next_steps=["Porównaj decyzje"]),
                        cases=[case], scores=scores, assessment_id="fixture-id", latest=2)

        def stage9_view(query):
            source = {"absent": root / "empty", "blind": blind}.get(query.get("fixture"), stage9)
            return original_stage9(query, source)

        original_render, original_stage9 = web.render, stage9_review.stage9_view
        patches = (
            (web, "connect", partial(connect, root)), (web, "render", partial(original_render, root=root)),
            (reference, "load", lambda name, expected=None: load(name, root, expected)),
            (timeline, "load", lambda name, root=root, expected=None: load(name, root, expected)),
            (timeline, "comparison_inputs", partial(timeline.comparison_inputs, root)),
            (timeline, "comparison_reference", partial(timeline.comparison_reference, root)),
            (results, "baseline_view", baseline), (comparison, "stage8_view", stage8),
            (assessment, "assessment_view", assessment_view), (stage9_review, "stage9_view", stage9_view),
        )
        for module, name, replacement in patches:
            stack.enter_context(patch.object(module, name, replacement))
        yield dict(source=rows[0]["key"], production=digest(ref["ids"][0]), pair=pair["key"])


class MaterialViewerTests(TestCase):
    def test_every_page_renders_on_readonly_synthetic_fixture(self):
        with viewer_fixture() as ids, closing(web.connect(readonly=True)) as db:
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            cases = [
                ({}, "collection", "Archiwum źródeł"),
                ({"item": ids["source"]}, "detail", ACTIVITY),
                ({"page": "production"}, "collection", "Kalendarz produkcyjny"),
                ({"page": "production", "event": ids["production"]}, "detail", ACTIVITY),
                ({"page": "timeline"}, "diagnostic", "Chronologia"),
                ({"page": "baseline"}, "dashboard", "Baseline · SOL High"),
                ({"page": "baseline", "case": ids["pair"]}, "detail", "Baseline · SOL High"),
                ({"page": "assessment"}, "diagnostic", "Ocena decyzji i wpisów"),
                ({"page": "stage8"}, "dashboard", "Co zmieniło się w kalendarzu?"),
                ({"page": "stage8", "case": ids["pair"]}, "detail", ACTIVITY),
                ({"page": "stage9"}, "dashboard", "Historia i jakość decyzji"),
                ({"page": "stage9", "case": "1"}, "detail", ACTIVITY),
            ]
            for params, screen, title in cases:
                with self.subTest(params=params):
                    html = web.render(db, params)
                    self.assertIn(f'data-screen="{screen}"', html)
                    self.assertEqual(html.count('<h1>'), 1)
                    self.assertIn(f'<h1>{title}</h1>', html)
                    self.assertIn('href="/static/style.css"', html)
                    self.assertNotIn('<style>', html)
                    self.assertNotIn('<script>', html)
                    self.assertNotIn('method="post"', html)
            shown = web.render(db, {"item": ids["source"]})
            self.assertIn('&lt;script&gt;to jest treść źródła&lt;/script&gt;', shown)

    def test_filters_and_score_table_preserve_navigation_and_focus(self):
        with viewer_fixture(), closing(web.connect(readonly=True)) as db:
            for requested, revision in (({}, 2), ({"rev": "1"}, 1)):
                with self.subTest(revision=revision):
                    html = web.render(db, {"page": "assessment", **requested})
                    self.assertIn('href="#main">Przejdź do treści</a>', html)
                    self.assertIn('<main id="main" class="wrap" tabindex="-1">', html)
                    navigation = html.split('aria-label="Wersja oceny">')[1].split('</nav>')[0]
                    self.assertEqual(navigation.count('aria-current="page"'), 1)
                    self.assertIn(f'href="?page=assessment&amp;rev={revision}" aria-current="page"', navigation)
                    self.assertIn('aria-label="Zestawienie ocen" tabindex="0"', html)
                    self.assertEqual(html.count('scope="col"'), 5)
                    self.assertIn('<td>0</td>', html)
                    self.assertIn('id="case-1" tabindex="-1"', html)

            production = web.render(db, {"page": "production", "filter": "diff"})
            self.assertIn('id="list" tabindex="-1"', production)
            self.assertIn('<label data-active-filter>Stan wpisu', production)
            self.assertIn('<option value="diff" selected>', production)

    def test_stage9_distinguishes_zero_from_unknown_usage(self):
        with viewer_fixture(), closing(web.connect(readonly=True)) as db:
            original = stage9_review.stage9_view

            def reported_usage(query):
                view = original(query)
                view['usage']['A'].update(input=0, usd=0, timeline=[dict(at=PUBLISHED, tokens=0)])
                view['usage']['B'].update(input=None, usd=None, timeline=[dict(at=PUBLISHED, tokens=None)])
                return view

            with patch.object(stage9_review, 'stage9_view', reported_usage):
                html = web.render(db, {"page": "stage9"})

        self.assertIn('<strong>0</strong> tokenów wejścia', html)
        self.assertIn('Brak danych o tokenach wejścia', html)
        self.assertEqual(html.count('<progress max="100000" value="0"'), 1)
        self.assertEqual(html.count('class="viewer-sparkline-missing"'), 1)
        self.assertIn('brak danych o tokenach"', html)
        self.assertIn('· 0 USD', html)
        self.assertIn('Brak danych o koszcie', html)

    def test_error_routes_keep_http_status_and_escape_query(self):
        from http.client import HTTPConnection
        from http.server import ThreadingHTTPServer
        from threading import Thread

        with viewer_fixture(), ThreadingHTTPServer(("127.0.0.1", 0), web.Handler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                paths = [
                    ('/?page=%3Cscript%3Efixture-marker%3C/script%3E', {}, 400, 'html'),
                    ('/?page=timeline&step=-1', {}, 400, 'html'),
                    ('/nieznana', {}, 404, 'html'),
                    ('/static/other.css', {}, 404, 'html'),
                    ('/static/../web.py', {}, 404, 'html'),
                    ('/static/style.css', {'Host': 'example.test'}, 404, 'html'),
                    ('/static/style.css', {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Dest': 'style'}, 404, 'html'),
                    ('/static/style.css', {}, 200, 'css'),
                ]
                for path, headers, expected, media in paths:
                    with self.subTest(path=path, headers=headers), closing(
                        HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                    ) as connection:
                        connection.request("GET", path, headers=headers)
                        response = connection.getresponse()
                        body = response.read().decode()
                        self.assertEqual(response.status, expected)
                        self.assertEqual(response.getheader('Content-Type'), f'text/{media}; charset=utf-8')
                        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                        self.assertEqual(response.getheader('Referrer-Policy'), 'no-referrer')
                        self.assertEqual(response.getheader('X-Content-Type-Options'), 'nosniff')
                        csp = response.getheader('Content-Security-Policy')
                        self.assertIn("default-src 'none'; style-src 'self'; frame-ancestors 'none'", csp)
                        self.assertNotIn('unsafe-inline', csp)
                        self.assertNotIn('fixture-marker', body)
                        if media == 'css':
                            self.assertIn('.viewer-calendar', body)
                        else:
                            self.assertIn('data-screen="diagnostic"', body)
            finally:
                server.shutdown()
                worker.join()
