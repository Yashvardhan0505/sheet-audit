import argparse
from pathlib import Path

from .generate import DEFAULT_MODEL, build_all, generate
from .inject import inject_dir

p = argparse.ArgumentParser(prog="sheet_audit")
p.add_argument("--data", type=Path, default=Path("data"))
sub = p.add_subparsers(dest="cmd", required=True)
g = sub.add_parser("generate", help="ask a local Ollama model for spreadsheet specs, then build them")
g.add_argument("--limit", type=int, help="only the first N topics")
g.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama model name (default {DEFAULT_MODEL})")
sub.add_parser("build", help="rebuild data/clean/*.xlsx from data/specs/*.json")
i = sub.add_parser("inject", help="plant errors into data/clean, write data/injected")
i.add_argument("--per-type", type=int, default=2)
i.add_argument("--seed", type=int, default=0)
c = sub.add_parser("check", help="run the rules-based checker on one .xlsx and print a review")
c.add_argument("file", type=Path)
sc = sub.add_parser("score", help="measure the checker on data/injected against the planted errors")
sc.add_argument("--misses", action="store_true", help="also list the planted errors it missed")
e = sub.add_parser("explain", help="show failing formulas and what the cells they read hold")
e.add_argument("ids", nargs="*", help="workbook ids, e.g. ws001 (default: all)")
args = p.parse_args()

if args.cmd == "generate":
    generate(args.data, args.model, args.limit)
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
elif args.cmd == "score":
    from .score import format_score, score
    result = score(args.data / "clean", args.data / "injected")
    print(format_score(result))
    if args.misses:
        print("\nMissed:")
        for r in result["misses"]:
            print(f"  {r['file']}: {r['sheet']}!{r['cell']}  {r['before']} -> {r['after']}")
