"""Ask a local open-weight model (via Ollama) to build realistic engineering
spreadsheets, as JSON specs.

Each spec is saved to data/specs/<id>.json (the source of truth, diffable in
git) and built into data/clean/<id>.xlsx. Re-running skips ids that exist.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import ollama

from .spec import SPEC_SCHEMA, build_workbook, evaluate, problems

DEFAULT_MODEL = "qwen2.5:7b"

TOPICS = [
    "monthly AWS cost estimate for a three-tier web app (compute, storage, data transfer)",
    "Kubernetes cluster capacity plan for the next four quarters",
    "sprint budget for a 6-person engineering team over 6 sprints",
    "engineering hiring plan with salaries and ramp-up for one year",
    "database storage growth projection over 24 months",
    "CI/CD pipeline cost comparison between two providers",
    "on-call rotation hours and compensation for a quarter",
    "API rate-limit capacity plan per customer tier",
    "build-vs-buy cost comparison for an observability platform over 3 years",
    "cloud GPU training cost estimate for several model sizes",
    "SLA uptime and error-budget tracker for 5 services",
    "software licence renewal budget for an engineering org",
    "load-test results summary with p50/p95/p99 latency per endpoint",
    "technical debt backlog prioritised by effort and impact score",
    "data pipeline cost per TB processed across 4 stages",
    "CDN bandwidth cost forecast by region",
    "mobile app release plan with QA hours per feature",
    "incident postmortem metrics: MTTR and MTTD by month",
    "microservices migration plan with effort estimates per service",
    "vendor comparison scorecard for three logging tools",
    "server hardware refresh plan with depreciation",
    "team velocity and story point burndown over 8 sprints",
    "LLM inference cost estimate per 1,000 requests for three model sizes",
    "disaster recovery cost comparison: warm standby vs pilot light",
    "Snowflake warehouse credit usage forecast",
    "engineering OKR progress tracker with weighted scores",
    "test coverage and defect density by module",
    "contractor vs full-time engineer cost comparison over two years",
    "SaaS unit economics: infra cost per active user by month",
    "network bandwidth capacity plan for an office expansion",
    "object storage tiering savings estimate (hot, cool, archive)",
    "release-train schedule with feature freeze and staffing hours",
    "security tooling budget with per-seat and per-host pricing",
    "message queue throughput sizing for peak events",
    "code review turnaround metrics by team",
    "ML model evaluation results across 5 experiments with averages",
    "edge device fleet power and connectivity cost",
    "data warehouse query cost by department chargeback",
    "Redis cache sizing and cost by environment",
    "engineering training budget per employee and course",
    "multi-region deployment cost estimate with replication traffic",
    "bug bounty programme payouts by severity per quarter",
    "feature flag rollout plan with traffic percentages and error rates",
    "IoT sensor data ingestion volume and storage cost forecast",
    "developer laptop procurement and refresh budget",
    "search cluster (Elasticsearch) node sizing plan",
    "quarterly engineering headcount cost by department",
    "API gateway pricing comparison by monthly request volume",
    "backup storage retention cost under three retention policies",
    "monthly cloud cost anomaly report against budget by service",
]

# The held-out set: topics never used while the checker was being written. Its
# numbers are the ones to quote; the development set above is where the rules
# were tuned, so its numbers are optimistic.
HELDOUT_TOPICS = [
    "Kafka cluster partition and broker sizing for three traffic scenarios",
    "monthly Azure cost estimate for a data analytics platform",
    "GCP BigQuery storage and query cost by team for a quarter",
    "load balancer and NAT gateway cost comparison across two clouds",
    "engineering intern programme budget with stipends and mentor hours",
    "uptime report per region with monthly availability percentages",
    "container image registry storage and egress cost forecast",
    "serverless function invocation cost by service and month",
    "QA automation ROI: manual test hours saved per release",
    "data labelling project budget by annotation task type",
    "monitoring alert volume and noise ratio by team",
    "VPN and zero-trust access licence cost by headcount growth",
    "web app performance budget: page weight and load time per page",
    "Postgres read-replica sizing and cost by environment",
    "annual cloud reserved-instance savings versus on-demand",
    "engineering conference travel budget per attendee",
    "service ownership matrix with on-call load per engineer",
    "email delivery service cost by monthly send volume",
    "game server fleet capacity for peak concurrent players",
    "video transcoding cost per minute across three resolutions",
    "support ticket escalations to engineering by product area per month",
    "embedded firmware build matrix with test hours per board",
    "data retention policy storage cost by data class over 5 years",
    "A/B test results summary with conversion rates and uplift",
    "lab sample processing throughput and reagent cost",
    "DNS and certificate management cost across domains",
    "deployment frequency and change failure rate by quarter",
    "third-party API spend (maps, SMS, payments) by month",
    "search relevance evaluation scores across 4 ranking models",
    "warehouse robotics fleet maintenance cost per unit",
    "SOC 2 audit preparation effort and cost by control area",
    "office network switch and access point refresh budget",
    "data centre rack power and cooling budget",
    "notification service throughput and cost by channel",
    "chaos engineering experiment schedule with engineer hours",
    "open-source dependency upgrade effort by repository",
    "translation and localisation cost per language for an app",
    "batch job runtime and compute cost by nightly pipeline",
    "employee onboarding IT equipment cost per new hire by role",
    "streaming analytics cluster cost: Flink vs Spark Streaming",
    "API latency SLO compliance by endpoint per week",
    "browser and device test matrix cost on a cloud testing service",
    "petabyte-scale data lake storage tier cost projection",
    "GPU cluster utilisation and idle cost by research team",
    "release hotfix count and engineering hours by month",
    "customer data platform event volume and cost by source",
    "vehicle telematics data cost per vehicle per month",
    "hackathon budget with prizes, food and venue per team",
    "software estimation: story points to hours by team",
    "secrets manager and KMS key usage cost by service",
    "geospatial tile server cache sizing and bandwidth cost",
    "electric vehicle charging network capacity for a campus",
    "biometric device rollout cost across office sites",
    "speech-to-text API cost by hours of audio per month",
    "product analytics seat licences by department",
    "recommendation model retraining cost by frequency",
    "solar panel output and savings estimate for a server room",
    "observability data ingestion cost by log, metric and trace volume",
    "penetration test findings count and remediation hours by severity",
    "lab equipment depreciation for a hardware engineering team",
    "mobile push notification delivery rate and cost by platform",
    "inventory of cloud VMs with rightsizing savings",
    "WAN link utilisation and upgrade cost by branch office",
    "help desk staffing model by ticket volume and handle time",
    "time-series database retention and downsampling storage cost",
    "printer and print-server fleet cost per floor",
    "wiki and documentation hosting cost by team",
    "machine vision camera fleet storage cost per site",
    "payment processing fees by method and monthly volume",
    "code quality metrics: lint warnings and complexity by service",
    "on-premise to cloud migration cost over three years",
    "app store revenue share and infrastructure cost per subscriber",
    "devops toolchain licence consolidation savings",
    "quarterly bug intake versus fixes by component",
    "satellite ground station data download cost per pass",
    "MLOps feature store storage and serving cost",
    "backup restore drill timings by system against target RTO",
    "graphics rendering farm cost per frame for three projects",
    "IT asset disposal and recycling cost by device type",
    "data engineering team capacity plan by quarter",
]
assert not set(HELDOUT_TOPICS) & set(TOPICS) and len(set(HELDOUT_TOPICS)) == len(HELDOUT_TOPICS)

# Each set: (topics, id prefix, seed offset). Held-out seeds differ from the
# development seeds so no workbook is a rerun of one already seen.
TOPIC_SETS = {"dev": (TOPICS, "ws", 0), "heldout": (HELDOUT_TOPICS, "ho", 1000)}

PROMPT = """Build a realistic spreadsheet that an engineer would make for: {topic}.

Requirements:
- 2 or 3 sheets. Put assumptions (rates, prices, growth %) on their own sheet and reference them from the calculation sheet(s) with cross-sheet references such as Inputs!B3.
- Use a header row, then rows of line items. Calculated columns should use formulas, copied down consistently.
- Reference fixed rates with absolute references (e.g. $B$2) where you would in real Excel.
- Include totals, subtotals or averages using SUM, AVERAGE, MIN or MAX where they make sense.
- Use only standard Excel functions. 20 to 80 non-empty cells per sheet.
- Numbers must be plain numbers (no units or % signs inside number cells; write 0.15 for 15%). Formulas start with "=".
Build it the way you normally would; do not add deliberate mistakes."""


def generate_one(model: str, topic: str, seed: int) -> dict | None:
    response = ollama.chat(
        model=model,
        messages=[{"role": "user", "content": PROMPT.format(topic=topic)}],
        format=SPEC_SCHEMA,
        # Ollama's default context is too small for a whole workbook as JSON.
        # The seed makes a rerun of the same topic give the same workbook.
        # num_predict stops a model stuck repeating itself; real workbooks are
        # well under it, and a cut-off one is skipped below.
        options={"num_ctx": 16384, "seed": seed, "num_predict": 10000},
    )
    if response.done_reason == "length":
        print("  skipped: output was cut off")
        return None
    try:
        spec = json.loads(response.message.content)
    except json.JSONDecodeError as e:
        print(f"  skipped: invalid JSON ({e})")
        return None
    spec["_meta"] = {"topic": topic, "model": model, "seed": seed}
    return spec


def generate(data_dir: Path, model: str, limit: int | None = None, topic_set: str = "dev") -> None:
    topics, prefix, seed0 = TOPIC_SETS[topic_set]
    specs_dir, clean_dir = data_dir / "specs", data_dir / "clean"
    specs_dir.mkdir(parents=True, exist_ok=True)
    other = {p.stem[:2] for p in specs_dir.glob("*.json")} - {prefix}
    if other:
        raise SystemExit(f"{specs_dir} already holds specs of another set ({', '.join(sorted(other))}...): "
                         "keep each set in its own --data folder.")
    for i, topic in enumerate(topics[:limit]):
        sid = f"{prefix}{i:03d}"
        spec_path = specs_dir / f"{sid}.json"
        if spec_path.exists():
            continue
        print(f"[{sid}] {topic}", flush=True)
        try:
            spec = generate_one(model, topic, seed=seed0 + i)
        except (httpx.HTTPError, ollama.ResponseError) as e:
            print(f"  skipped: Ollama error ({e}); rerun to retry")
            continue
        if spec is not None:
            # write then rename, so a stop mid-write never leaves half a spec behind
            tmp = spec_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(spec, indent=1))
            tmp.replace(spec_path)
    build_all(specs_dir, clean_dir)


def build_all(specs_dir: Path, clean_dir: Path) -> None:
    """Build every spec into .xlsx and write an index noting workbooks whose
    formulas don't evaluate. Those are kept: errors the model made by itself
    are part of the study, not noise to delete."""
    clean_dir.mkdir(parents=True, exist_ok=True)
    index = []
    for spec_path in sorted(specs_dir.glob("*.json")):
        spec = json.loads(spec_path.read_text())
        out = clean_dir / f"{spec_path.stem}.xlsx"
        issues = []
        try:
            build_workbook(spec, issues).save(out)
            probs = problems(evaluate(out))
        except Exception as e:  # e.g. the model wrote an invalid cell reference
            print(f"  {spec_path.stem}: could not build ({e})")
            out.unlink(missing_ok=True)  # never leave a half-checked workbook for inject to pick up
            index.append({"id": spec_path.stem, "title": spec.get("title"), "build_error": str(e)})
            continue
        index.append({"id": spec_path.stem, "title": spec["title"],
                      "topic": spec.get("_meta", {}).get("topic"),
                      "spec_issues": issues, "eval_problems": probs})
        print(f"  {spec_path.stem}: built; {len(issues)} cell(s) repaired, "
              f"{len(probs)} formula(s) fail to evaluate")
    (clean_dir / "index.json").write_text(json.dumps(index, indent=1))
