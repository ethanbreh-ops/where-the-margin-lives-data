"""Step 2 of PLAN-v2: power of the holdout rule against D = 10 points. Development data only.

Simulated holdout: 3 distinct development models, 250 development tasks drawn with replacement (same tasks
for all three), top 20% (N//5) by cost, equal-weight pooled lift, 90% whole-task percentile bootstrap that
recomputes N, k and the ranking in every replicate, then the three verdicts.

Score of a run: s = z + (effect) + H*noise, z = normal score of the run's real cost rank within its model.
H*noise is a small fresh jitter per drawn run so that a task drawn twice acts as two similar tasks.
  Mechanism A "shift costs":  outcomes are the real ones; effect = delta * wrong, one delta for the trio.
      Wrong rates and cross-model outcome dependence are exactly the development ones.
  Mechanism B "redraw outcomes": cost ranks are the real ones; wrong ~ Bernoulli(p),
      logit p = alpha_m + beta * task difficulty from the other 11 models + gamma * z, one gamma for the trio,
      alpha_m solved so each model keeps its real wrong rate; beta fitted once and then held.
delta / gamma is solved PER TRIO so that the trio's true pooled lift equals the target.
True lift = exact top-20% lift of the generating distribution (infinite tasks), never from the drawn sample.

Needs numpy, pandas and scipy (nothing else in this repo does). About 4 minutes on 14 cores:
  python snapshots/review_rule/simulate_power.py
"""
import os
os.environ.setdefault("OMP_NUM_THREADS", "1"); os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import hashlib, itertools, json, sys, time
from multiprocessing import Pool
import numpy as np, pandas as pd
from scipy.special import expit, ndtr
from scipy.stats import norm, rankdata

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(REPO, "data", "review_rule", "power.json")
SEED, D, NT, H = 20261228, 10.0, 250, 0.15
SIMS, BOOT, CHUNK = 2000, 1000, 100
TARGETS = [0, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 20, 22, 25, 30]


def load():
    d = pd.read_csv(REPO + "/data/swebench/instances.csv", dtype={"resolved": str},
                    usecols=["submission", "instance_id", "resolved", "exit_status", "cost_reported"])
    d = d[d.submission != "20260219_mini-v2.0.0_gpt-5-2-codex"]
    h = {i: hashlib.sha256(i.encode()).hexdigest() for i in d.instance_id.unique()}
    dev = sorted(h, key=h.get)[:250]
    d = d[d.instance_id.isin(dev)]                       # the other 250 tasks are dropped here, unused
    piv = lambda c: d.pivot(index="submission", columns="instance_id", values=c)[dev]
    sub = (piv("exit_status") == "Submitted").values
    res = piv("resolved"); assert res.isin(["True", "False"]).values.all()
    wrong = (res == "False").values
    cost = piv("cost_reported").values.astype(float); assert np.isfinite(cost[sub]).all()
    assert sub.shape == (12, 250)
    return list(res.index), sub, wrong, cost


def true_lift(s, p, h):
    """Top-20% lift (points) when score = s + h*N(0,1) and P(wrong) = p, tasks equally likely."""
    lo, hi = s.min() - 6 * h - 1e-9, s.max() + 6 * h + 1e-9
    for _ in range(60):
        c = (lo + hi) / 2
        if ndtr((s - c) / h).mean() > 0.2: lo = c
        else: hi = c
    a = ndtr((s - (lo + hi) / 2) / h)
    return 100 * ((a * p).sum() / a.sum() - p.mean())


def solve_alpha(eta, rate):
    lo, hi = -40., 40.
    for _ in range(60):
        c = (lo + hi) / 2
        if expit(c + eta).mean() < rate: lo = c
        else: hi = c
    return (lo + hi) / 2


def setup(h):
    names, sub, wrong, cost = load()
    z = np.full(cost.shape, np.nan)
    for m in range(12):
        n = sub[m].sum(); z[m, sub[m]] = norm.ppf((rankdata(cost[m, sub[m]]) - .5) / n)
    # difficulty: other 11 models' wrong rate on the task (logit, half-count smoothing), standardised
    oth = wrong.sum(0)[None] - wrong
    d = np.log((oth + .5) / (11 - oth + .5)); d = (d - d.mean()) / d.std()
    # pooled logistic fit with model intercepts (Newton)
    mi, ti = np.nonzero(sub); y = wrong[mi, ti].astype(float)
    X = np.column_stack([np.eye(12)[mi], d[mi, ti], z[mi, ti]]); b = np.zeros(14)
    for _ in range(30):
        q = expit(X @ b); b += np.linalg.solve(X.T @ (X * (q * (1 - q))[:, None]), X.T @ (y - q))
    beta, gfit = b[12], b[13]
    grid = {"A": np.linspace(-3, 5, 321), "B": np.linspace(-5, 8, 321)}
    L = {k: np.zeros((12, 321)) for k in grid}; alpha = np.zeros((12, 321))
    for m in range(12):
        o = sub[m]; zz, w = z[m, o], wrong[m, o].astype(float)
        for j, g in enumerate(grid["A"]): L["A"][m, j] = true_lift(zz + g * w, w, h)
        for j, g in enumerate(grid["B"]):
            eta = beta * d[m, o] + g * zz
            alpha[m, j] = solve_alpha(eta, w.mean()); L["B"][m, j] = true_lift(zz, expit(alpha[m, j] + eta), h)
    return dict(names=names, sub=sub, wrong=wrong, cost=cost, z=z, d=d, beta=beta, gfit=gfit, grid=grid, L=L,
                h=h, trios=np.array(list(itertools.combinations(range(12), 3))))


def world(S, mech, trio, par):
    """score mean s and P(wrong) p on every task for the trio, plus exact true lift of each model."""
    s = S["z"][trio].copy(); p = S["wrong"][trio].astype(float); tl = []
    for i, m in enumerate(trio):
        o = S["sub"][m]
        if mech == "A": s[i] = s[i] + par * p[i]
        else:
            eta = S["beta"] * S["d"][m] + par * S["z"][m]
            p[i] = expit(solve_alpha(eta[o], S["wrong"][m, o].mean()) + eta)
        tl.append(true_lift(s[i, o], p[i, o], S["h"]))
    return s, p, np.array(tl)


def solve_par(S, mech, trio, target):
    f, g = S["L"][mech][trio].mean(0), S["grid"][mech]
    j = np.nonzero((f[:-1] <= target) & (f[1:] > target))[0]
    if len(j) == 0: raise ValueError(f"target {target} unreachable for {mech} {trio}")
    j = j[0]; return g[j] + (target - f[j]) / (f[j + 1] - f[j]) * (g[j + 1] - g[j])


def pooled_lift(score, wr, sub, C):
    """C: (B, tasks) copy counts. Pooled lift per row, re-ranked; copies of a run adjacent; k = N//5."""
    out = np.zeros(len(C))
    for i in range(len(score)):
        idx = np.nonzero(sub[i])[0]; idx = idx[np.argsort(-score[i, idx], kind="stable")]
        c = C[:, idx]; cum = np.cumsum(c, 1); N = cum[:, -1]; k = N // 5
        w = wr[i, idx].astype(np.float32)
        out += np.clip(k[:, None] - (cum - c), 0, c).astype(np.float32) @ w / k - c.astype(np.float32) @ w / N
    return 100 * out / len(score)


def simulate(S, mech, target, rng):
    trio = np.sort(rng.choice(12, 3, replace=False))
    if target == "as_observed": par = 0.0 if mech == "A" else S["gfit"]
    else: par = solve_par(S, mech, trio, target)
    s, p, tl = world(S, mech, trio, par)
    t = rng.integers(0, NT, NT)
    score = s[:, t] + S["h"] * rng.standard_normal((3, NT)); sub = S["sub"][trio][:, t]
    wr = rng.random((3, NT)) < p[:, t]
    est = pooled_lift(score, wr, sub, np.ones((1, NT), np.int32))[0]
    C = rng.multinomial(NT, np.full(NT, 1 / NT), size=BOOT).astype(np.int32)
    lo, hi = np.percentile(pooled_lift(score, wr, sub, C), [5, 95])
    cc = [np.corrcoef(wr[a][sub[a] & sub[b]], wr[b][sub[a] & sub[b]])[0, 1] for a, b in ((0, 1), (0, 2), (1, 2))]
    return [tl.mean(), est, lo, hi, 100 * np.mean([wr[i, sub[i]].mean() for i in range(3)]), np.mean(cc),
            tl.min(), tl.max(), par]


_S = {}
def job(a):
    mech, h, target, si, ch = a
    if h not in _S: _S[h] = setup(h)
    rng = np.random.default_rng(np.random.SeedSequence([SEED, ord(mech), int(h * 1000), si, ch]))
    return a, [simulate(_S[h], mech, target, rng) for _ in range(CHUNK)]


def summarise(R):
    T, est, lo, hi, wr, cc, tmin, tmax, par = np.array(R).T; n = len(T)
    P = lambda x: {"p": float(x.mean()), "mc_se": float(np.sqrt(x.mean() * (1 - x.mean()) / n))}
    return {"n_sims": n, "true_pooled_lift_mean": float(T.mean()), "true_pooled_lift_sd_across_trios": float(T.std()),
            "useful": P(lo > D), "not_useful": P(hi < D), "inconclusive": P(~((lo > D) | (hi < D))),
            "coverage_90": P((lo <= T) & (T <= hi)), "true_above_interval": P(T > hi), "true_below_interval": P(T < lo),
            "mean_estimate": float(est.mean()), "bias": float((est - T).mean()), "bias_mc_se": float((est - T).std() / n**.5),
            "sd_of_estimate_error": float((est - T).std()), "mean_interval_width": float((hi - lo).mean()),
            "mean_wrong_rate": float(wr.mean()), "mean_between_model_wrong_correlation": float(np.nanmean(cc)),
            "mean_lowest_model_true_lift": float(tmin.mean()), "mean_highest_model_true_lift": float(tmax.mean()),
            "mean_effect_parameter": float(par.mean())}


def crossing(rows, key, level, rng):
    """True lift where the probability crosses `level`: linear interpolation between grid points; Monte Carlo SE by redrawing every grid probability (binomial)."""
    x = np.array([r["true_pooled_lift_mean"] for r in rows]); n = np.array([r["n_sims"] for r in rows])
    p = np.array([r[key]["p"] for r in rows]); sgn = 1 if key == "useful" else -1
    def f(q):
        g = sgn * (q - level)                         # rising through 0 for useful, falling-curve sign-flipped
        j = np.nonzero((g[:-1] < 0) & (g[1:] >= 0) if sgn > 0 else (g[:-1] <= 0) & (g[1:] > 0))[0]
        if len(j) == 0: return np.nan
        j = j[0]; return x[j] - g[j] / (g[j + 1] - g[j]) * (x[j + 1] - x[j])
    bs = [f(rng.binomial(n, p) / n) for _ in range(500)]
    v = f(p)                                          # null when the grid never reaches the level
    return {"true_lift": None, "mc_se": None} if np.isnan(v) else {"true_lift": float(v), "mc_se": float(np.nanstd(bs))}


def selftest(S):
    """Identity draw must give the real development lifts; fast bootstrap must equal a literal one."""
    sc = np.where(S["sub"], S["cost"], 0); one = np.ones((1, 250), np.int32); obs = {}
    for m in range(12):
        idx = np.nonzero(S["sub"][m])[0]; o = idx[np.argsort(-S["cost"][m, idx])]; w = S["wrong"][m, o]
        lit = 100 * (w[:len(o) // 5].mean() - w.mean())
        obs[S["names"][m]] = lit
        assert abs(lit - pooled_lift(sc[m:m + 1], S["wrong"][m:m + 1], S["sub"][m:m + 1], one)[0]) < 1e-4
    rng = np.random.default_rng(1)
    for _ in range(50):
        tr = rng.choice(12, 3, replace=False); t = rng.integers(0, 250, 250); L = []
        for m in tr:
            u = t[S["sub"][m, t]]; u = u[np.argsort(-S["cost"][m, u], kind="stable")]; w = S["wrong"][m, u]
            L.append(100 * (w[:len(u) // 5].mean() - w.mean()))
        C = np.bincount(t, minlength=250)[None].astype(np.int32)
        assert abs(np.mean(L) - pooled_lift(sc[tr], S["wrong"][tr], S["sub"][tr], C)[0]) < 1e-4
    # exact truth formula against a 2-million-run brute-force draw
    for mech in "AB":
        tr = np.array([0, 5, 9]); s, p, tl = world(S, mech, tr, solve_par(S, mech, tr, 10)); g = []
        for i, m in enumerate(tr):
            t = rng.choice(np.nonzero(S["sub"][m])[0], 2_000_000); x = s[i, t] + S["h"] * rng.standard_normal(len(t))
            w = rng.random(len(t)) < p[i, t]; g.append(100 * (w[x >= np.quantile(x, .8)].mean() - w.mean()))
        assert abs(tl.mean() - 10) < .1 and np.abs(np.array(g) - tl).max() < .3, (tl, g)
    return obs


if __name__ == "__main__":
    t0 = time.time(); S = setup(H); obs = selftest(S); print("selftest ok", round(time.time() - t0, 1), "s", flush=True)
    full = TARGETS + ["as_observed"]
    plan = [("A", H, full), ("B", H, full), ("A", 0.03, [5, 10, 15, 16, 17, 18])]   # last = jitter check
    jobs = [(m, h, t, si, c) for m, h, ts in plan for si, t in enumerate(ts) for c in range(SIMS // CHUNK)]
    res = {}
    with Pool(14) as pool:
        for a, r in pool.imap_unordered(job, jobs): res.setdefault(a[:4], {})[a[4]] = r
    rng = np.random.default_rng(SEED); out = {}
    for m, h, ts in plan:
        rows = []
        for si, t in enumerate(ts):
            q = res[(m, h, t, si)]; r = summarise(sum((q[c] for c in sorted(q)), [])); r["target"] = t; rows.append(r)
        g = [r for r in rows if r["target"] != "as_observed"]
        at10 = next(r for r in g if r["target"] == 10)
        e = {"jitter": h, "settings": rows, "p_useful_at_true_10": at10["useful"], "p_not_useful_at_true_10": at10["not_useful"],
             "true_lift_for_80pct_useful": crossing(g, "useful", .8, rng)}
        if h == H: e["true_lift_below_which_80pct_not_useful"] = crossing(g, "not_useful", .8, rng)
        out[f"{m}_jitter{h}"] = e
    both = S["sub"][:, None] & S["sub"][None]; w = S["wrong"]
    pc = [np.corrcoef(w[a][both[a, b]], w[b][both[a, b]])[0, 1] for a in range(12) for b in range(a)]
    trioL = [S["L"]["A"][t][:, np.argmin(abs(S["grid"]["A"]))].mean() for t in S["trios"]]
    J = {"design": __doc__, "seed": SEED, "D": D, "sims_per_setting": SIMS, "bootstrap_replicates": BOOT,
         "development_reference": {"observed_lift_points": obs, "mean_observed_lift": float(np.mean(list(obs.values()))),
            "mean_wrong_rate": float(100 * np.mean([w[m, S["sub"][m]].mean() for m in range(12)])),
            "mean_pairwise_wrong_correlation": float(np.mean(pc)),
            "trio_lift_at_delta0_min_median_max": [float(v) for v in np.quantile(trioL, [0, .5, 1])]},
         "mechanism_B_fit": {"beta_difficulty": float(S["beta"]), "gamma_cost": float(S["gfit"])},
         "results": out, "seconds": round(time.time() - t0, 1)}
    json.dump(J, open(OUT, "w"), indent=1)
    print(json.dumps(J["development_reference"], indent=0), J["mechanism_B_fit"], J["seconds"])
    for k, e in out.items():
        print("\n" + k, {a: b for a, b in e.items() if a != "settings"})
        for r in e["settings"]:
            print(f"{str(r['target']):>11} T={r['true_pooled_lift_mean']:5.2f} U={r['useful']['p']:.3f} N={r['not_useful']['p']:.3f} "
                  f"I={r['inconclusive']['p']:.3f} cov={r['coverage_90']['p']:.3f} hiMiss={r['true_above_interval']['p']:.3f} loMiss={r['true_below_interval']['p']:.3f} "
                  f"bias={r['bias']:+.2f} sd={r['sd_of_estimate_error']:.2f} wid={r['mean_interval_width']:.2f} wr={r['mean_wrong_rate']:.1f} cc={r['mean_between_model_wrong_correlation']:.2f} "
                  f"mods={r['mean_lowest_model_true_lift']:.1f}..{r['mean_highest_model_true_lift']:.1f} par={r['mean_effect_parameter']:.2f}")
