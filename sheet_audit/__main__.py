import argparse
from pathlib import Path

from .generate import DEFAULT_MODEL, build_all, generate
from .inject import inject_dir
from .review import DEFAULT_REVIEW_MODEL, REVIEWERS

import sys

# Model text can hold characters a Windows console code page cannot print (→, 中).
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(errors="replace")

p = argparse.ArgumentParser(prog="sheet_audit")
p.add_argument("--data", type=Path, default=Path("data"))
sub = p.add_subparsers(dest="cmd", required=True)
g = sub.add_parser("generate", help="ask a local Ollama model for spreadsheet specs, then build them")
g.add_argument("--limit", type=int, help="only the first N topics")
g.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama model name (default {DEFAULT_MODEL})")
g.add_argument("--set", dest="topic_set", choices=["dev", "heldout"], default="dev",
               help="which topic list: dev (ws ids, where the rules were tuned) or heldout (ho ids, never tuned on)")
sub.add_parser("build", help="rebuild data/clean/*.xlsx from data/specs/*.json")
i = sub.add_parser("inject", help="plant errors into data/clean, write data/injected")
i.add_argument("--per-type", type=int, default=2)
i.add_argument("--seed", type=int, default=0)
c = sub.add_parser("check", help="run the rules-based checker on one .xlsx and print a review")
c.add_argument("file", type=Path)
r = sub.add_parser("review", help="review one .xlsx with the AI or the hybrid reviewer")
r.add_argument("file", type=Path)
sc = sub.add_parser("score", help="measure a reviewer on data/injected against the planted errors")
sc.add_argument("--misses", action="store_true", help="also list the planted errors it missed")
sc.add_argument("--limit", type=int, help="score a fixed random sample of N planted errors (a quick trial)")
lb = sub.add_parser("label", help="hand-label what a reviewer flags on the untouched workbooks")
mode = lb.add_mutually_exclusive_group()
mode.add_argument("--second", action="store_true", help="label already-labelled issues again, blind, for agreement")
mode.add_argument("--agreement", action="store_true", help="show agreement (Cohen's kappa) between the two passes")
mode.add_argument("--settle", action="store_true", help="decide the issues where the two passes disagree")
cp = sub.add_parser("compare", help="several reviewers in one results table, with 95%% intervals")
cp.add_argument("reviewers", nargs="+", metavar="REVIEWER[@MODEL]",
                help="e.g. rules hybrid@qwen2.5:14b union ai (the first is the baseline for differences)")
cp.add_argument("--model", default=DEFAULT_REVIEW_MODEL, help="model for reviewers given without @MODEL")
cp.add_argument("--limit", type=int, help="a fixed random sample of N planted errors (a quick trial)")
cp.add_argument("--out", type=Path, help="also write the table to this Markdown file")
for sp, default in ((r, "ai"), (sc, "rules"), (lb, "rules")):
    sp.add_argument("--reviewer", choices=REVIEWERS, default=default)
    sp.add_argument("--model", default=DEFAULT_REVIEW_MODEL,
                    help=f"Ollama model for the ai/hybrid reviewers (default {DEFAULT_REVIEW_MODEL})")
e = sub.add_parser("explain", help="show failing formulas and what the cells they read hold")
e.add_argument("ids", nargs="*", help="workbook ids, e.g. ws001 (default: all)")
args = p.parse_args()

if args.cmd == "generate":
    try:
        generate(args.data, args.model, args.limit, args.topic_set)
    except KeyboardInterrupt:
        sys.exit("\nStopped. Finished workbooks are saved; rerun the same command to continue, "
                 "then it builds them all.")
elif args.cmd == "build":
    build_all(args.data / "specs", args.data / "clean")
elif args.cmd == "inject":
    recs = inject_dir(args.data / "clean", args.data / "injected", args.per_type, args.seed)
    by_type = {}
    for r in recs:
        by_type[r["type"]] = by_type.get(r["type"], 0) + 1
    print(f"{len(recs)} injected errors: {by_type}")
elif args.cmd == "explain":
    from .spec import explain
    paths = [args.data / "clean" / f"{i}.xlsx" for i in args.ids] or sorted((args.data / "clean").glob("*.xlsx"))
    for path in paths:
        lines = explain(path)
        heads = [l for l in lines if not l.startswith(" ")]
        roots = sum(l.endswith("[ROOT]") for l in heads)
        print(f"== {path.stem}: {len(heads)} failing formula(s), {roots} root cause(s)")
        print("\n".join(lines))
elif args.cmd == "check":
    from .check import check, report
    print(report(args.file, check(args.file)))
elif args.cmd == "compare":
    import httpx
    import ollama

    from .compare import compare
    try:
        table = compare(args.data, args.reviewers, args.model, args.limit,
                        progress=lambda m: print(m, file=sys.stderr, flush=True))
    except KeyboardInterrupt:
        sys.exit("\nStopped. Answers so far are saved; rerun the same command to continue.")
    except (ConnectionError, httpx.HTTPError, ollama.ResponseError) as e:
        sys.exit(f"Ollama error: {e}\nIs Ollama running, and are the models pulled? "
                 "Answers so far are saved; rerun to continue.")
    print(table)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(table + "\n", encoding="utf-8")
        print(f"\nWritten to {args.out}")
else:
    import httpx
    import ollama

    from .review import make_reviewer
    reviewer = make_reviewer(args.reviewer, args.model, args.data / "reviews")
    try:
        if args.cmd == "review":
            from .check import report
            print(report(args.file, reviewer(args.file)))
        elif args.cmd == "label":
            from . import label
            if args.agreement:
                print(label.agreement(args.data, reviewer))
            elif args.settle:
                label.settle(args.data, reviewer)
            elif args.second:
                label.second_pass(args.data, reviewer)
            else:
                label.run(args.data, reviewer)
        elif args.cmd == "score":
            from .score import final_labels, format_score, score
            slow = args.reviewer != "rules"
            result = score(args.data / "clean", args.data / "injected", reviewer, args.limit,
                           progress=(lambda m: print(m, file=sys.stderr, flush=True)) if slow else None)
            print(f"Reviewer: {args.reviewer}" + (f" ({args.model})" if slow else ""))
            print(format_score(result, final_labels(args.data)))
            if slow:
                from .review import unusable_answers
                mode = {"judge-all": "hybrid", "hybrid": "hybrid-medium", "union": "ai"}.get(args.reviewer, args.reviewer)
                bad, n = unusable_answers(args.data / "reviews", args.model, mode)
                print(f"Model answers that could not be used (cut off, invalid JSON, wrong shape): {bad} of {n}"
                      + (" - those workbooks count as 'nothing found'" if bad else ""))
            if args.misses:
                print("\nMissed:")
                for m in result["misses"]:
                    print(f"  {m['file']}: {m['sheet']}!{m['cell']}  {m['before']} -> {m['after']}")
    except KeyboardInterrupt:
        sys.exit("\nStopped. Answers so far are saved; rerun the same command to continue.")
    except (ConnectionError, httpx.HTTPError, ollama.ResponseError) as e:
        sys.exit(f"Ollama error: {e}\nIs Ollama running, and is the model pulled (ollama pull {args.model})? "
                 "Answers so far are saved; rerun to continue.")
