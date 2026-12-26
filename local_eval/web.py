"""Loopback-only viewer. Never fetch content or send user data to external sites."""

import json
from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from app.core import digest

from .frozen import load
from .storage import ROOT, connect, day, local

KINDS = dict(
    message="Wiadomości",
    announcement="Ogłoszenia",
    school_event="Terminarz",
    substitution="Zastępstwa",
)
APP = Path(__file__).resolve().parents[1] / "app"
STYLE = APP / "static/style.css"
env = Environment(
    loader=FileSystemLoader([Path(__file__).parent, APP / "templates"]),
    autoescape=True,
    undefined=StrictUndefined,
)
env.globals.update(
    kinds=KINDS,
    digest=digest,
    day=day,
    stamp=lambda value: (
        local(value).strftime("%d.%m.%Y %H:%M:%S") if value else "brak daty"
    ),
    url=lambda **kw: "?" + urlencode(kw),
)
PAGES = {
    "archive": "Archiwum",
    "production": "Produkcja",
    "timeline": "Chronologia",
    "baseline": "Baseline",
    "assessment": "Ocena",
    "stage8": "Etap 8",
    "stage9": "Etap 9",
}


def archive(db, rows, q):
    imports = [
        dict(i, stats=json.loads(i["summary"]))
        for i in db.execute("SELECT * FROM imports ORDER BY id DESC")
    ]
    current = list({r["sid"]: r for r in rows}.values())
    months = {
        m: Counter(r["kind"] for r in current if day(r).startswith(m))
        for m in sorted({day(r)[:7] for r in current})
    }
    selected = [r for r in rows if r["key"] == q.get("item")]

    def matches(r):
        s = r["source"]
        return (
            (not q.get("kind") or r["kind"] == q["kind"])
            and (not q.get("month") or day(r).startswith(q["month"]))
            and (not q.get("gap") or not s["text"] or not s["published_at"])
            and q.get("q", "").strip().casefold()
            in " ".join(s[k] for k in ("title", "sender", "text")).casefold()
        )

    results = sorted(filter(matches, current), key=lambda r: r["visible"], reverse=True)
    daily = Counter(day(r) for r in results)
    chart = []
    if daily:
        d = date.fromisoformat(min(daily))
        while d <= date.fromisoformat(max(daily)):
            n = daily[str(d)]
            chart.append((str(d), n, round(100 * n / max(daily.values()))))
            d += timedelta(days=1)
    return dict(
        imports=imports,
        current=current,
        selected=selected,
        results=results,
        months=months,
        chart=chart,
        unknown=sum(not r["source"]["published_at"] for r in current),
        blank=sum(r["kind"] == "message" and not r["source"]["text"] for r in current),
        reconstructed=sum(r["precision"] == "reconstructed" for r in current),
    )


def render(db, params, root=ROOT):
    page = params.get("page", "archive")
    if page not in PAGES:
        raise ValueError("page")
    template = page
    pin = load("sources", root, load("baseline", root)["data"]["sources"])
    rows = pin["data"]["rows"]
    if page == "stage9":
        from .stage9_review import stage9_view

        view = stage9_view(params)
    elif page == "stage8":
        from .comparison import stage8_view

        view = stage8_view(params)
    elif page == "assessment":
        from .assessment import assessment_view

        view = assessment_view(params)
    elif page == "baseline":
        from .results import baseline_view

        view = baseline_view(pin, params)
    elif page == "timeline":
        from .timeline import timeline_view

        view = timeline_view(pin, params)
    elif page == "production":
        from .reference import reference_view

        view = reference_view(pin, params)
    else:
        view = archive(db, rows, params)
    return env.get_template(template + ".html").render(
        pages=PAGES,
        page=page, q=params, rows=rows, pin=pin, **view
    )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if (
            self.headers.get("Host") != "127.0.0.1:" + str(self.server.server_port)
            or (
                self.headers.get("Sec-Fetch-Site", "none")
                not in ("none", "same-origin")
                and self.headers.get("Sec-Fetch-Dest") != "document"
            )
        ):
            self.error_page(404)
            return
        try:
            target = urlsplit(self.path)
        except ValueError:
            self.error_page(400)
            return
        if target.path == "/static/style.css":
            try:
                css = STYLE.read_bytes()
            except OSError:
                self.error_page(404)
            else:
                self.respond(200, css, "text/css; charset=utf-8")
            return
        if target.path != "/":
            self.error_page(404)
            return
        try:
            params = dict(parse_qsl(target.query, max_num_fields=16))
            with closing(connect(readonly=True)) as db:
                db.execute("BEGIN")
                data = render(db, params).encode()
        except (ValueError, KeyError, OSError):
            self.error_page(400)
            return
        self.respond(200, data, "text/html; charset=utf-8")

    def error_page(self, status):
        title, message = {
            400: ("Nie można otworzyć widoku", "Sprawdź zakres, filtr lub dostępność zapisanych danych."),
            404: ("Nie znaleziono strony", "Ten adres jest niedostępny w lokalnym podglądzie."),
        }[status]
        data = env.get_template("error.html").render(title=title, message=message).encode()
        self.respond(status, data, "text/html; charset=utf-8")

    def respond(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(data)


def serve():
    with ThreadingHTTPServer(("127.0.0.1", 8765), Handler) as server:
        server.serve_forever()
