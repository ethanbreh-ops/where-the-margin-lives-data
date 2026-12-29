"""Amendment after scoring: finish the list-price sensitivity check for Kimi K2 Thinking.

  python snapshots/review_rule/amend_repricing.py --cache <raw files from fetch_holdout.py>
  python snapshots/review_rule/amend_repricing.py          # reuse the saved token counts

Why: the locked parser looks for cached tokens in two places. Kimi's files keep them in
a third (usage.cached_tokens), so every Kimi run was "repriced" at the uncached rate and
its repriced cost equalled its logged cost. Found by an independent reproduction after
the holdout was scored. The locked code and holdout.json are left as they were. This
check cannot change the verdict; both versions are reported.

Writes data/review_rule/kimi_cached_tokens.csv and data/review_rule/repricing_amendment.json.
"""

import argparse
import csv
import io
import json
from pathlib import Path

import fetch_holdout as fh
import review_rule as rr

KIMI = "20251210_mini-v1.17.2_kimi-k2-thinking"
TOKENS = rr.OUT / "kimi_cached_tokens.csv"
SEEDS = (rr.SEED, 1, 2, 3, 4, 5, 6, 7, 8, 9)


def cached_tokens(traj):
    """(cached input tokens, calls that report none) for one Kimi trajectory."""
    seen = [((m.get("extra") or {}).get("response") or {}).get("usage", {}).get("cached_tokens")
            for m in traj["messages"] if m.get("role") == "assistant"]
    return sum(v or 0 for v in seen), sum(v is None for v in seen)


def save_tokens(cache):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["instance_id", "cached_tokens", "calls_without_count"])
    for path in sorted((cache / KIMI).glob("*.traj.json")):
        traj = json.loads(path.read_text(encoding="utf-8"))
        w.writerow([path.name.removesuffix(".traj.json"), *cached_tokens(traj)])
    TOKENS.write_bytes(buf.getvalue().encode("utf-8"))


def reprice(runs, cached):
    """Kimi at list price with cached input at the cached rate; other models unchanged."""
    pin, pcache, pout = fh.LIST_PRICE[KIMI]
    out = []
    for r in runs:
        if r["submission"] == KIMI:
            hit = cached[r["instance_id"]]
            tin = r["total"] - r["output"]
            r = r | {"repriced": ((tin - hit) * pin + hit * pcache + r["output"] * pout) / 1e6}
        out.append(r)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--cache", type=Path)
    args = p.parse_args()
    if args.cache:
        save_tokens(args.cache)
    with open(TOKENS, encoding="utf-8", newline="") as f:
        cached = {r["instance_id"]: int(r["cached_tokens"]) for r in csv.DictReader(f)}
    _, tasks = rr.split_tasks(r["instance_id"] for r in rr.load_development())
    runs = reprice(rr.load_holdout(), cached)
    out = rr.repriced(runs, tasks)
    submitted = [r for r in runs if r["exit_status"] == "Submitted"]
    spend = {s: {"logged": sum(r["cost"] for r in submitted if r["submission"] == s),
                 "list_price": sum(r["repriced"] for r in submitted if r["submission"] == s)}
             for s in rr.HOLDOUT}
    # Does the cost-minus-output call depend on the random seed?
    index = {t: i for i, t in enumerate(tasks)}
    models = [rr.Model([r | {"cost": r["repriced"]} for r in submitted if r["submission"] == s],
                       index, ("cost", "output")) for s in rr.HOLDOUT]
    lows = {}
    for seed in SEEDS:
        _, diff = rr.bootstrap(models, len(tasks), seed=seed)
        lows[str(seed)] = rr.percentile([v[0] for v in diff["output"]], 0.05)
    rr.write_json(rr.OUT / "repricing_amendment.json", {
        "reason": "Kimi cached tokens were not read, so the locked check did not reprice Kimi",
        "locked_version": json.loads((rr.OUT / "holdout.json").read_text(encoding="utf-8"))[
            "repriced_sensitivity"],
        "amended_version": out,
        "cost_minus_output_lower_bound_by_seed": lows,
        "spend_usd": spend})
    print(json.dumps({"amended": out, "lows": lows, "spend": spend}, indent=1))


if __name__ == "__main__":
    main()
