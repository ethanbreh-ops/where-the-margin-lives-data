"""Does an AI agent's run cost tell you which finished answers a person should check?

Rule tested: within one model's batch of submitted answers, review the 20% that cost
the most. Lift = share of reviewed answers that are wrong, minus the share of all
submitted answers that are wrong (the exact expectation from reviewing at random).

  python snapshots/review_rule/review_rule.py dev       # development half, 12 models
  python snapshots/review_rule/review_rule.py holdout   # scored once, after prediction.json

Reads   data/swebench/{instances.csv,calls.csv.gz}, data/review_rule/holdout_runs.csv
Writes  data/review_rule/{development,holdout}.json

Fixed before the holdout was downloaded: the task split, the 20% budget, the ranking,
the tie-break, D and the verdict table. `holdout` refuses to run unless prediction.json,
the three scripts it hashes and the downloaded rows are all committed unchanged, or if a
holdout result already exists.
Standard library only.
"""

import argparse
import csv
import gzip
import hashlib
import json
import math
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SWEBENCH = ROOT / "data" / "swebench"
OUT = ROOT / "data" / "review_rule"

DUPLICATE = "20260219_mini-v2.0.0_gpt-5-2-codex"  # byte-identical copy of gpt-5-2-high
HOLDOUT = (
    "20251201_mini-v1.17.1_glm-4.6",
    "20251210_mini-v1.17.2_kimi-k2-thinking",
    "20251211_mini-v1.17.2_gpt-5.2-2025-12-11",
)
D = 10.0  # minimum useful lift, percentage points
EPS = 1e-10  # points; a tie within rounding error never earns a verdict
RANKINGS = ("cost", "calls", "output", "total", "first_input")
BASELINES = RANKINGS[1:]
CHECKPOINTS = (10, 20)
REPLICATES = 10_000
SEED = 20261228
RUN_COLUMNS = ["submission", "instance_id", "exit_status", "resolved", *RANKINGS,
               "spend_10", "spend_20", "repriced", "unpriced"]


def task_hash(iid):
    return hashlib.sha256(iid.encode("utf-8")).hexdigest()


def split_tasks(iids):
    """(development, holdout) halves: the 250 lowest SHA-256 hashes, then the rest."""
    ordered = sorted(set(iids), key=task_hash)
    if len(ordered) != 500:
        raise ValueError(f"expected 500 tasks, got {len(ordered)}")
    return ordered[:250], ordered[250:]


def verdict_from(text):
    return {"True": True, "False": False}.get(text)  # blank = missing verdict


def load_development():
    """All runs of the 12 development models, as RUN_COLUMNS records."""
    calls = defaultdict(list)
    with gzip.open(SWEBENCH / "calls.csv.gz", "rt", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["submission"] != DUPLICATE:
                calls[r["submission"], r["instance_id"]].append(
                    (int(r["call_idx"]), int(r["input_tokens"] or 0), float(r["cost_usd"])))
    runs = []
    with open(SWEBENCH / "instances.csv", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["submission"] == DUPLICATE:
                continue
            c = sorted(calls[r["submission"], r["instance_id"]])
            cost = float(r["cost_reported"])
            if len(c) != int(r["n_calls"]) or abs(sum(x[2] for x in c) - cost) > 1e-6:
                raise ValueError(f"calls do not reconcile: {r['submission']} {r['instance_id']}")
            runs.append({
                "submission": r["submission"], "instance_id": r["instance_id"],
                "exit_status": r["exit_status"], "resolved": verdict_from(r["resolved"]),
                "cost": cost, "calls": len(c), "output": int(r["output_tokens"] or 0),
                "total": int(r["input_tokens"] or 0) + int(r["output_tokens"] or 0),
                "first_input": c[0][1] if c else None,
                **{f"spend_{t}": sum(x[2] for x in c[:t]) if len(c) > t else None
                   for t in CHECKPOINTS},
            })
    return runs


def load_holdout():
    num = lambda v: float(v) if v != "" else None  # noqa: E731
    with open(OUT / "holdout_runs.csv", encoding="utf-8", newline="") as f:
        return [r | {"resolved": verdict_from(r["resolved"])}
                | {k: num(r[k]) for k in RUN_COLUMNS[4:]}
                for r in csv.DictReader(f)]


def ranked(runs, key):
    """Highest first; ties go to the lower task hash."""
    return sorted(runs, key=lambda r: (-r[key], task_hash(r["instance_id"])))


def percentile(values, p):
    """Linear interpolation between order statistics (numpy's default)."""
    v = sorted(values)
    x = (len(v) - 1) * p
    lo = math.floor(x)
    return v[lo] + (v[min(lo + 1, len(v) - 1)] - v[lo]) * (x - lo)


def interval(low_values, high_values=None):
    """90% interval; with missing verdicts, low/high come from worst/best-case replicates."""
    return [percentile(low_values, 0.05), percentile(high_values or low_values, 0.95)]


def verdict(ci):
    if ci[0] > D + EPS:
        return "useful"
    return "not_useful" if ci[1] < D - EPS else "inconclusive"


class ZeroBudget(Exception):
    """A resample held fewer than five of a model's submitted runs."""


class Model:
    """One model's submitted runs, sorted once per ranking so replicates stay cheap."""

    def __init__(self, runs, task_index, rankings=RANKINGS):
        self.orders = {}
        for key in rankings:
            self.orders[key] = [(task_index[r["instance_id"]], r["resolved"] is False)
                                for r in ranked(runs, key)]
        self.tasks = [task_index[r["instance_id"]] for r in runs]
        self.wrong = [task_index[r["instance_id"]] for r in runs if r["resolved"] is False]
        self.missing = [task_index[r["instance_id"]] for r in runs if r["resolved"] is None]

    def reviewed(self, key, m, k):
        """(wrong among the top k, {task: reviewed copies} for missing verdicts)."""
        left, caught, unknown = k, 0, {}
        for task, wrong in self.orders[key]:
            c = m[task]
            if not c:
                continue
            take = c if c < left else left
            if wrong:
                caught += take
            elif task in self.missing:
                unknown[task] = take
            left -= take
            if not left:
                break
        return caught, unknown

    def lifts(self, m):
        """{ranking: (worst, best)} and {baseline: (worst, best)} for task multiplicities m."""
        n = sum(map(m.__getitem__, self.tasks))
        k = n // 5
        if not k:
            raise ZeroBudget
        f = sum(map(m.__getitem__, self.wrong))
        got = {key: self.reviewed(key, m, k) for key in self.orders}

        def bounds(point, effects):
            return (100 * (point + sum(min(0, e) for e in effects)),
                    100 * (point + sum(max(0, e) for e in effects)))

        out = {key: bounds(c / k - f / n, [u.get(t, 0) / k - m[t] / n for t in self.missing])
               for key, (c, u) in got.items()}
        diff = {}
        if "cost" in got:
            c0, u0 = got["cost"]
            diff = {key: bounds((c0 - c) / k,
                                [(u0.get(t, 0) - u.get(t, 0)) / k for t in self.missing])
                    for key, (c, u) in got.items() if key != "cost"}
        return out, diff


def mean(xs):
    return sum(xs) / len(xs)


def pooled(models, m):
    each = [x.lifts(m) for x in models]
    side = lambda part, key, s: mean([e[part][key][s] for e in each])  # noqa: E731
    lift = {key: (side(0, key, 0), side(0, key, 1)) for key in each[0][0]}
    diff = {key: (side(1, key, 0), side(1, key, 1)) for key in each[0][1]}
    return lift, diff


def bootstrap(models, n_tasks, replicates=REPLICATES, seed=SEED):
    """Resample whole tasks (one draw shared by every model); re-rank in each replicate."""
    rng = random.Random(seed)
    lift, diff = defaultdict(list), defaultdict(list)
    for _ in range(replicates):
        m = [0] * n_tasks
        for t in rng.choices(range(n_tasks), k=n_tasks):
            m[t] += 1
        a, b = pooled(models, m)
        for key, v in a.items():
            lift[key].append(v)
        for key, v in b.items():
            diff[key].append(v)
    return lift, diff


def why_infeasible(by_model):
    """Reasons the cost ranking of submitted runs cannot be rebuilt. Empty = feasible."""
    reasons = []
    for s, rs in sorted(by_model.items()):
        blank = sum(not re.fullmatch(r"[A-Za-z_]\w*", r["exit_status"] or "") for r in rs)
        if blank:
            reasons.append(f"{s}: {blank} runs without a usable exit status")
        sub = [r for r in rs if r["exit_status"] == "Submitted"]
        bad = sum(r["cost"] is None or not math.isfinite(r["cost"]) or r["cost"] <= 0 for r in sub)
        if bad:
            reasons.append(f"{s}: {bad} submitted runs without a positive cost")
        elif len(sub) < 5:
            reasons.append(f"{s}: only {len(sub)} submitted runs, so none would be reviewed")
    return reasons


def primary(runs, tasks, replicates=REPLICATES):
    """The primary test and the cost-versus-simple-count comparison."""
    index = {t: i for i, t in enumerate(tasks)}
    by_model = defaultdict(list)
    for r in runs:
        if r["instance_id"] in index:
            by_model[r["submission"]].append(r)
    submitted = {s: [r for r in rs if r["exit_status"] == "Submitted"]
                 for s, rs in sorted(by_model.items())}
    exits = dict(Counter(r["exit_status"] for rs in by_model.values() for r in rs))
    reasons = why_infeasible(by_model)
    if reasons:
        return {"verdict": "infeasible", "reasons": reasons, "exit_counts": exits}
    # A baseline that cannot be rebuilt for every submitted run is dropped, never patched
    infeasible = sorted(key for key in RANKINGS
                        if any(r[key] is None for rs in submitted.values() for r in rs))
    usable = [key for key in RANKINGS if key not in infeasible]
    models = {s: Model(rs, index, usable) for s, rs in submitted.items()}
    ones = [1] * len(tasks)
    per_model = {}
    for s, rs in submitted.items():
        k = len(rs) // 5
        top = {key: ranked(rs, key)[:k] for key in usable}
        lifts, _ = models[s].lifts(ones)
        per_model[s] = {
            "N": len(rs), "k": k, "F": sum(r["resolved"] is False for r in rs),
            "missing_verdicts": sum(r["resolved"] is None for r in rs),
            "C": {key: sum(r["resolved"] is False for r in t) for key, t in top.items()},
            "lift": {key: v[0] if v[0] == v[1] else list(v) for key, v in lifts.items()},
            "reviewed_sha256": hashlib.sha256("\n".join(sorted(
                r["instance_id"] for r in top["cost"])).encode()).hexdigest(),
        }
    point, dpoint = pooled(list(models.values()), ones)
    try:
        boot, dboot = bootstrap(list(models.values()), len(tasks), replicates)
    except ZeroBudget:  # never discard or redraw the resample
        return {"verdict": "infeasible", "exit_counts": exits,
                "reasons": ["a bootstrap resample left a model with nothing to review"]}
    any_missing = any(m.missing for m in models.values())
    worst, best = ([v[s] for v in boot["cost"]] for s in (0, 1))
    outcomes = {verdict(interval(worst)), verdict(interval(best))}
    show = lambda v: list(v) if any_missing else v[0]  # noqa: E731
    span = lambda vs: interval([v[0] for v in vs], [v[1] for v in vs])  # noqa: E731
    return {
        "dev_tasks_sha256" if len(submitted) == 12 else "holdout_tasks_sha256":
            hashlib.sha256("\n".join(tasks).encode()).hexdigest(),
        "exit_counts": exits,
        "exit_counts_by_model": {s: dict(Counter(r["exit_status"] for r in rs))
                                 for s, rs in sorted(by_model.items())},
        "models": per_model,
        "pooled": {key: show(v) for key, v in point.items()},
        "pooled_ci": {key: span(v) for key, v in boot.items()},
        "diff": {key: show(v) for key, v in dpoint.items()},
        "diff_ci": {key: span(v) for key, v in dboot.items()},
        "missing_verdict_cases": {"worst": interval(worst), "best": interval(best)},
        "verdict": outcomes.pop() if len(outcomes) == 1 else "inconclusive",
        "infeasible_rankings": infeasible,
    }


# --- checks that explain, never decide ---------------------------------------------

def other_rates(runs):
    """{(task, scored model): share of the OTHER development models that solved it}."""
    solved = defaultdict(dict)
    for r in runs:
        if r["resolved"] is not None:
            solved[r["instance_id"]][r["submission"]] = r["resolved"]
    def rate(iid, sub):
        v = [ok for s, ok in solved[iid].items() if s != sub]
        return sum(v) / len(v)
    return rate


def band(rate):
    return "hard" if rate < 0.5 else "middle" if rate < 0.9 else "easy"


def bands(runs, tasks, rate):
    groups, keep = defaultdict(list), set(tasks)
    for r in runs:
        if r["instance_id"] in keep and r["exit_status"] == "Submitted" and r["resolved"] is not None:
            groups[band(rate(r["instance_id"], r["submission"])), r["submission"]].append(r)
    out = {}
    for name in ("hard", "middle", "easy"):
        n_rev = n_wrong = n_runs = 0
        expected = 0.0
        for (b, _), rs in sorted(groups.items()):
            if b != name:
                continue
            k = len(rs) // 5
            n_runs += len(rs)
            n_rev += k
            n_wrong += sum(r["resolved"] is False for r in ranked(rs, "cost")[:k])
            expected += k * sum(r["resolved"] is False for r in rs) / len(rs)
        out[name] = {"runs": n_runs, "reviewed": n_rev, "reviewed_wrong": n_wrong,
                     "expected_wrong": expected,
                     "lift": 100 * (n_wrong - expected) / n_rev if n_rev else None}
    return out


def fixed_effects(runs, tasks):
    """Gap in wrong rate between reviewed and other runs, in points: with model effects
    only, then with model and task effects. Standard errors are clustered by task."""
    keep = set(tasks)
    by_model = defaultdict(list)
    for r in runs:
        if r["instance_id"] in keep and r["exit_status"] == "Submitted" and r["resolved"] is not None:
            by_model[r["submission"]].append(r)
    rows = []
    for s, rs in sorted(by_model.items()):
        top = {r["instance_id"] for r in ranked(rs, "cost")[: len(rs) // 5]}
        rows += [(s, r["instance_id"], float(r["instance_id"] in top),
                  float(r["resolved"] is False)) for r in rs]

    def residual(values, group_cols):
        v = list(values)
        for _ in range(500 if len(group_cols) > 1 else 1):
            moved = 0.0
            for col in group_cols:
                tot, cnt = defaultdict(float), Counter()
                for row, x in zip(rows, v):
                    tot[row[col]] += x
                    cnt[row[col]] += 1
                avg = {g: tot[g] / cnt[g] for g in tot}
                moved = max([moved, *(abs(a) for a in avg.values())])
                v = [x - avg[row[col]] for row, x in zip(rows, v)]
            if moved < 1e-12:
                break
        return v

    out = {}
    for name, cols in (("model_effects", (0,)), ("model_and_task_effects", (0, 1))):
        x, y = residual([r[2] for r in rows], cols), residual([r[3] for r in rows], cols)
        xx = sum(a * a for a in x)
        if xx <= 1e-20:  # reviewed runs never differ within a group: not identified
            out[name] = {"gap": None, "se": None}
            continue
        beta = sum(a * b for a, b in zip(x, y)) / xx
        score = defaultdict(float)
        for row, a, b in zip(rows, x, y):
            score[row[1]] += a * (b - beta * a)
        se = math.sqrt(sum(v * v for v in score.values())) / xx
        out[name] = {"gap": 100 * beta, "se": 100 * se}
    return out


def midrun(runs, tasks):
    """Exploratory: rank runs still active after call T by spend so far."""
    keep, out = set(tasks), {}
    for t in CHECKPOINTS:
        by_model = defaultdict(list)
        for r in runs:
            if r["instance_id"] in keep and r[f"spend_{t}"] is not None:
                by_model[r["submission"]].append(r)
        unknown = Counter(r["submission"] for r in runs if r["instance_id"] in keep
                          and (r["calls"] or 0) > t and r[f"spend_{t}"] is None)
        lifts = {}
        for s, rs in sorted(by_model.items()):
            k = len(rs) // 5
            if k and not unknown[s]:
                bad = lambda xs: sum(r["resolved"] is not True for r in xs)  # noqa: E731
                lifts[s] = 100 * (bad(ranked(rs, f"spend_{t}")[:k]) / k - bad(rs) / len(rs))
        out[str(t)] = {"pooled": mean(list(lifts.values())) if lifts else None,
                       "eligible": sum(map(len, by_model.values())), "models": lifts,
                       "active_runs_without_spend": dict(unknown)}
    return out


def break_even(per_model):
    """Loss-to-review-cost ratio W/R above which these reviews pay for themselves
    against no review: k / (s*C). s = chance a review prevents the loss (an input)."""
    k = sum(m["k"] for m in per_model.values())
    c = sum(m["C"]["cost"] for m in per_model.values())
    f_rand = sum(m["k"] * m["F"] / m["N"] for m in per_model.values())
    return {"k": k, "C_cost_rule": c, "C_random_expected": f_rand,
            "W_over_R": {f"s={s}": {"cost_rule": k / (s * c) if c else None,
                                    "random": k / (s * f_rand) if f_rand else None}
                         for s in (1.0, 0.5, 0.25)}}


def repriced(runs, tasks, replicates=REPLICATES):
    """Sensitivity, never the verdict: rank by tokens x list price instead of logged cost.
    Some v1.17 runs logged a cost that leaves out visible output tokens."""
    if any(r["repriced"] is None for r in runs if r["exit_status"] == "Submitted"):
        return {"would_be_verdict": "infeasible"}
    out = primary([r | {"cost": r["repriced"], "unpriced": None} for r in runs], tasks, replicates)
    if out["verdict"] == "infeasible":
        return {"would_be_verdict": "infeasible", "reasons": out["reasons"]}
    return {"pooled": out["pooled"]["cost"], "ci": out["pooled_ci"]["cost"],
            "would_be_verdict": out["verdict"], "diff": out["diff"], "diff_ci": out["diff_ci"],
            "models": {s: m["lift"]["cost"] for s, m in out["models"].items()}}


def zero_priced(runs, tasks):
    """Warning only: submitted runs with calls logged at $0, and how many reviewed runs
    would change if those calls were priced at list price."""
    keep, out = set(tasks), {}
    for s in sorted({r["submission"] for r in runs}):
        rs = [r for r in runs if r["submission"] == s and r["instance_id"] in keep
              and r["exit_status"] == "Submitted"]
        full = [r | {"cost": r["cost"] + (r["unpriced"] or 0)} for r in rs]
        a, b = ({r["instance_id"] for r in ranked(x, "cost")[: len(rs) // 5]} for x in (rs, full))
        out[s] = {"runs": sum(bool(r["unpriced"]) for r in rs), "reviewed_changed": len(a - b)}
    return out


def analyse(runs, tasks, dev_runs, replicates=REPLICATES):
    out = primary(runs, tasks, replicates)
    if out["verdict"] == "infeasible":
        return out
    out["bands"] = bands(runs, tasks, other_rates(dev_runs))
    out["fixed_effects"] = fixed_effects(runs, tasks)
    out["midrun"] = midrun(runs, tasks)
    out["break_even"] = break_even(out["models"])
    out["replicates"], out["seed"] = replicates, SEED
    return out


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(obj, indent=1) + "\n").encode("utf-8"))


def code_hash(path=__file__):
    """SHA-256 of a source file with LF line endings, so checkouts on any system agree."""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


LOCKED_CODE = {
    "review_rule.py": "snapshots/review_rule/review_rule.py",
    "fetch_holdout.py": "snapshots/review_rule/fetch_holdout.py",
    "extract_trajectories.py": "snapshots/swebench/extract_trajectories.py",
}
LOCKED_FIELDS = ("code_sha256", "D_points", "predicted_lift_points", "tolerance_points",
                 "predicted_verdict", "strongest_baseline", "predicted_cost_minus_baseline")


def committed(rel):
    """The file's bytes, if the working copy is what HEAD holds; otherwise exit."""
    lf = lambda b: b.replace(b"\r\n", b"\n")  # noqa: E731
    show = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True)
    path = ROOT / rel
    if show.returncode or not path.exists() or lf(show.stdout) != lf(path.read_bytes()):
        sys.exit(f"refusing to run: {rel} is not committed unchanged")
    return show.stdout


def require_lock():
    """The committed prediction, after checking it is complete and the code matches it."""
    prediction = json.loads(committed("data/review_rule/prediction.json"))
    absent = [f for f in LOCKED_FIELDS if f not in prediction]
    if absent or set(prediction["code_sha256"]) != set(LOCKED_CODE):
        sys.exit(f"refusing to run: prediction.json is incomplete {absent}")
    for name, rel in LOCKED_CODE.items():
        committed(rel)
        if code_hash(ROOT / rel) != prediction["code_sha256"][name]:
            sys.exit(f"refusing to run: {name} differs from the version locked in prediction.json")
    return prediction


def score_prediction(prediction, out):
    """Forecast against result. Never affects the verdict."""
    observed = {s: m["lift"]["cost"] for s, m in out["models"].items()}
    observed["pooled"] = out["pooled"]["cost"]
    rows = {}
    for name, seen in observed.items():
        ends = seen if isinstance(seen, list) else [seen, seen]
        want = prediction["predicted_lift_points"][name]
        tol = prediction["tolerance_points"]["pooled" if name == "pooled" else "per_model"]
        rows[name] = {"predicted": want, "observed": seen, "tolerance": tol,
                      "within_tolerance": all(abs(x - want) <= tol for x in ends),
                      "positive": ends[0] > EPS}
    return rows


def score_holdout(dev_runs, holdout_tasks):
    prediction = require_lock()
    if (OUT / "holdout.json").exists():
        sys.exit("holdout already scored; it is scored once")
    committed("data/review_rule/holdout_runs.csv")
    manifest = json.loads(committed("data/review_rule/holdout_manifest.json"))
    if manifest["holdout_runs_sha256"] != code_hash(OUT / "holdout_runs.csv"):
        sys.exit("holdout_runs.csv differs from the downloaded version")
    runs = load_holdout()
    pairs = sorted((r["submission"], r["instance_id"]) for r in runs)
    if pairs != sorted((s, t) for s in HOLDOUT for t in holdout_tasks):
        sys.exit("holdout_runs.csv must hold each submission x held-out task exactly once")
    out = analyse(runs, holdout_tasks, dev_runs)
    base = out["strongest_baseline"] = prediction["strongest_baseline"]
    if out["verdict"] != "infeasible":
        out["cost_beats_strongest_baseline"] = (
            out["diff_ci"][base][0] > EPS if base in out["diff_ci"] else "infeasible")
        out["prediction_check"] = score_prediction(prediction, out)
        out["repriced_sensitivity"] = repriced(runs, holdout_tasks)
        out["zero_priced_calls"] = zero_priced(runs, holdout_tasks)
    out["holdout_runs_sha256"] = manifest["holdout_runs_sha256"]
    out["scored_at_commit"] = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("half", choices=["dev", "holdout"])
    half = p.parse_args().half
    dev_runs = load_development()
    dev_tasks, holdout_tasks = split_tasks(r["instance_id"] for r in dev_runs)
    if half == "dev":
        out = analyse(dev_runs, dev_tasks, dev_runs)
        out["strongest_baseline"] = max(BASELINES, key=lambda b: out["pooled"][b])
        write_json(OUT / "development.json", out)
    else:
        out = score_holdout(dev_runs, holdout_tasks)
        write_json(OUT / "holdout.json", out)
    print(json.dumps({k: v for k, v in out.items() if k != "models"}, indent=1))


if __name__ == "__main__":
    main()
