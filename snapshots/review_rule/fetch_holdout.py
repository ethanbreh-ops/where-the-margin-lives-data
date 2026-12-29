"""Download the three held-out submissions, only after the prediction is committed.

  python snapshots/review_rule/fetch_holdout.py --cache <dir outside the repo>

Refuses to run unless data/review_rule/prediction.json and the code it hashes are
committed unchanged, or if the holdout was already downloaded. Fetches the 250 held-out tasks per submission from the same
public S3 bucket as snapshots/swebench, and writes:
  data/review_rule/holdout_runs.csv       one row per run, columns as in review_rule.py
  data/review_rule/holdout_manifest.json  field and limit checks, S3 ETag of every trajectory,
                                          SHA-256 of every report and of holdout_runs.csv

This script never relates cost to outcome. mini-SWE-agent v1.17 differs from the v2.0.0
files the repo's parser was written for: per-call cost is saved only by some model
classes, so total cost comes from info.model_stats and every assistant message counts
as a call. Absent values stay blank, never 0.
"""

import argparse
import csv
import hashlib
import io
import json
import math
import sys
import urllib.parse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "swebench")]
import extract_trajectories as ex  # noqa: E402
import review_rule as rr  # noqa: E402

COST_TOLERANCE = 1e-6
# USD per million tokens (input, cached input, output): list prices around the run dates,
# from data/litellm/price_changes.csv. Used only for the repriced sensitivity check.
LIST_PRICE = {
    "20251201_mini-v1.17.1_glm-4.6": (0.6, 0.11, 2.2),
    "20251210_mini-v1.17.2_kimi-k2-thinking": (0.6, 0.15, 2.5),
    "20251211_mini-v1.17.2_gpt-5.2-2025-12-11": (1.75, 0.175, 14.0),
}


def number(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def first(*values):
    return next((v for v in values if v is not None), None)


def total(values):
    return None if not values or any(v is None for v in values) else sum(values)


def parse_run(sub, iid, traj, resolved):
    """One RUN_COLUMNS row plus the facts the field check needs."""
    info = traj.get("info") or {}
    config = info.get("config") or {}
    stats = info.get("model_stats") or {}
    calls = []
    for msg in traj.get("messages") or []:
        if msg.get("role") != "assistant":
            continue
        extra = msg.get("extra") or {}
        u = (extra.get("response") or {}).get("usage") or {}
        chat = "prompt_tokens" in u
        inp, out = ("prompt_tokens", "completion_tokens") if chat else ("input_tokens", "output_tokens")
        calls.append({
            "input": number(u.get(inp)), "output": number(u.get(out)),
            "cached": first(number(u.get("cache_read_input_tokens")),
                            number((u.get(f"{inp}_details") or {}).get("cached_tokens"))),
            "cost": first(number(extra.get("cost")), number(u.get("cost"))),
        })
    n = len(calls)
    cost, api_calls = number(stats.get("instance_cost")), number(stats.get("api_calls"))
    problems = []
    if cost == 0 and n:
        cost = None  # cost tracking switched off: unknown, not free
        problems.append("zero cost with calls")
    if api_calls != n:
        problems.append("api_calls differs from assistant messages")
    call_cost = total([c["cost"] for c in calls])
    if call_cost is None and n:
        problems.append("per-call cost missing")
    elif n and cost is not None and abs(call_cost - cost) > COST_TOLERANCE:
        problems.append("per-call cost does not sum to total")
    tin, tout = total([c["input"] for c in calls]), total([c["output"] for c in calls])
    if n and (tin is None or tout is None):
        problems.append("token usage missing")
    if n and any(c["cached"] is None for c in calls):
        problems.append("cached tokens not reported on some calls (repriced as uncached)")
    pin, pcache, pout = LIST_PRICE[sub]

    def list_price(c):
        hit = c["cached"] or 0
        return ((c["input"] - hit) * pin + hit * pcache + c["output"] * pout) / 1e6

    free = [c for c in calls if c["cost"] == 0 and (c["output"] or c["input"])]
    if free:
        problems.append("calls with tokens logged at $0")
    price = None
    if tin is not None and tout is not None:
        price = sum(map(list_price, calls))
        if not (math.isfinite(price) and price > 0):
            price = None
            problems.append("list price not positive")
        elif cost is not None and not 0.5 <= cost / price <= 2:
            problems.append("logged cost under half or over twice the list price")
    row = {
        "submission": sub, "instance_id": iid, "exit_status": info.get("exit_status") or "",
        "resolved": resolved, "cost": cost, "calls": n or None, "output": tout,
        "total": None if tin is None or tout is None else tin + tout,
        "first_input": calls[0]["input"] if calls else None,
        **{f"spend_{t}": total([c["cost"] for c in calls[:t]]) if n > t else None
           for t in rr.CHECKPOINTS},
        "repriced": price,
        "unpriced": sum(list_price(c) for c in free if None not in (c["input"], c["output"])) or None,
    }
    facts = {
        "model_type": config.get("model_type"), "mini_version": info.get("mini_version"),
        "cost_tracking": (config.get("model") or {}).get("cost_tracking"),
        "step_limit": (config.get("agent") or {}).get("step_limit"),
        "cost_limit": (config.get("agent") or {}).get("cost_limit"),
        "exit_status": row["exit_status"], "verdict_present": resolved is not None,
    }
    return row, facts, problems


def download(url, path):
    """Bytes of url, cached; None if the object does not exist."""
    if path.exists():
        return path.read_bytes()
    try:
        data = ex.get(url)
    except RuntimeError as e:
        if "HTTP Error 404" in str(e):  # any other failure stops the run
            return None
        raise
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--cache", required=True, type=Path, help="raw files go here, outside the repo")
    p.add_argument("--workers", type=int, default=16)
    args = p.parse_args()
    rr.require_lock()
    if (rr.OUT / "holdout_runs.csv").exists():
        sys.exit("holdout_runs.csv already exists; it is downloaded once")
    with open(rr.SWEBENCH / "instances.csv", encoding="utf-8", newline="") as f:
        _, tasks = rr.split_tasks(r["instance_id"] for r in csv.DictReader(f))
    rows, manifest = [], {}
    for sub in rr.HOLDOUT:
        listing = ex.list_trajs(sub)
        absent = [t for t in tasks if t not in listing]
        if absent:
            sys.exit(f"{sub}: {len(absent)} trajectories missing: test infeasible")

        def one(iid):
            raw = download(f"{ex.S3}/{urllib.parse.quote(listing[iid][0])}",
                           args.cache / sub / f"{iid}.traj.json")
            rep = download(f"{ex.S3}/bash-only/{sub}/logs/{urllib.parse.quote(iid)}/report.json",
                           args.cache / sub / f"{iid}.report.json")
            verdict, report_sha = None, None
            if rep is not None:
                report_sha = hashlib.sha256(rep).hexdigest()
                rep = json.loads(rep)
                verdict = rep.get(iid, rep).get("resolved")
            return *parse_run(sub, iid, json.loads(raw), verdict), report_sha

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            done = list(pool.map(one, sorted(tasks)))
        rows += [d[0] for d in done]
        count = lambda field: dict(Counter(str(d[1][field]) for d in done))  # noqa: E731
        manifest[sub] = {
            **{f: count(f) for f in done[0][1]},
            "problems": dict(Counter(x for d in done for x in d[2])),
            "blank_fields_submitted": {c: sum(d[0][c] is None for d in done
                                              if d[0]["exit_status"] == "Submitted")
                                       for c in (*rr.RANKINGS, "repriced")},
            "traj_etags": {iid: listing[iid][1] for iid in sorted(tasks)},
            "report_sha256": {d[0]["instance_id"]: d[3] for d in done},
        }
        print(sub, json.dumps({k: v for k, v in manifest[sub].items() if k not in ("traj_etags", "report_sha256")}, indent=1))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=rr.RUN_COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows({k: "" if v is None else v for k, v in r.items()} for r in rows)
    data = buf.getvalue().encode("utf-8")
    (rr.OUT / "holdout_runs.csv").write_bytes(data)
    manifest["holdout_runs_sha256"] = hashlib.sha256(data).hexdigest()
    rr.write_json(rr.OUT / "holdout_manifest.json", manifest)


if __name__ == "__main__":
    main()
