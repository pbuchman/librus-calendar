"""Local commands emit counts only."""

import argparse
from contextlib import closing

from .storage import ROOT, connect, history, import_file


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=[
            "dev",
            "full",
            "status",
            "serve",
            "reference",
            "freeze",
            "verify",
            "rehearse",
            "baseline",
            "preflight",
            "progress",
            "report",
            "review",
            "score",
            "prepare",
            "probe",
            "retire",
        ],
    )
    parser.add_argument("--expected")
    parser.add_argument(
        "--experiment", choices=("stage8", "stage9", "stage9-B", "stage9-C")
    )
    args = parser.parse_args()
    root = ROOT
    if (args.experiment or "").startswith("stage9"):
        from .stage9 import command

        print(command(args, root))
        return
    if args.action in ("review", "score", "prepare", "probe", "retire"):
        parser.error("experiment required")
    if args.experiment:
        from .full_replay import select, isolated

        if args.action not in ("baseline", "preflight", "progress", "report"):
            parser.error("unsupported experiment action")
        if args.action in ("baseline", "preflight") and not args.expected:
            parser.error("--expected required")
        root = ROOT / "stage8"
        if args.action in ("baseline", "preflight"):
            root = select(ROOT, args.expected)
            isolated(root)
    if args.action in ("report", "progress"):
        from .results import seal, snapshot

        if args.action == "report":
            print("result", seal(root))
            if args.experiment:
                from .comparison import seal_comparison

                print("comparison", seal_comparison())
        state = snapshot(root)
        print(
            {
                k: state.get(k)
                for k in (
                    "status",
                    "ticks",
                    "hours",
                    "instant",
                    "sources",
                    "events",
                    "completed",
                    "validation_errors",
                    "deferred_hours",
                    "unhandled",
                    "known_usd",
                    "first10",
                    "forecast",
                    "reason",
                )
            }
        )
        return
    if args.action in ("baseline", "preflight"):
        if not args.expected:
            parser.error("--expected is mandatory for baseline")
        from .baseline import run_baseline

        result = run_baseline(
            args.expected,
            root=root,
            candidate=bool(args.experiment),
            preflight=args.action == "preflight",
        )
        if result["status"] == "complete":
            from .results import seal

            print("result", seal(root))
        print(result["status"], result.get("ticks", result.get("calls")))
        return
    if args.action == "rehearse":
        from .timeline import rehearse

        print(rehearse(expected=args.expected))
        return
    if args.action in ("freeze", "verify"):
        from .timeline import freeze, verify

        if args.action == "freeze":
            freeze()
        print(verify(expected=args.expected))
        return
    if args.action == "reference":
        from .reference import freeze_reference

        print("reference", freeze_reference())
        return
    if args.action == "serve":
        from .web import serve

        return serve()
    with closing(connect(readonly=args.action == "status")) as db:
        if args.action == "full":
            from .frozen import freeze_sources

            print("sources", freeze_sources(db))
        if args.action == "dev":
            r = import_file(db, ROOT / (args.action + ".jsonl"), args.action)
            print(r["counts"], "gaps", len(r["gaps"]))
        rows = history(db)
        print(
            "sources",
            len({r["sid"] for r in rows}),
            "records",
            len(rows),
            "placeholders",
            sum(r["stub"] for r in rows),
        )


if __name__ == "__main__":
    main()
