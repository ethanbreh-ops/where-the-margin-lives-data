import io
import itertools
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import amend_repricing as ar  # noqa: E402
import fetch_holdout as fh  # noqa: E402
import review_rule as rr  # noqa: E402

GPT = "20251211_mini-v1.17.2_gpt-5.2-2025-12-11"


def run(i, cost, resolved, sub="m", status="Submitted", **extra):
    base = {"submission": sub, "instance_id": f"t{i}", "exit_status": status, "resolved": resolved,
            "cost": cost, "calls": cost, "output": cost, "total": cost, "first_input": -cost,
            "spend_10": None, "spend_20": None, "repriced": cost, "unpriced": None}
    return base | extra


def literal_lift(runs, m, index, key="cost"):
    """Copy every drawn run, sort the copies, cut at N//5."""
    copies = [r for r in runs for _ in range(m[index[r["instance_id"]]])]
    top = rr.ranked(copies, key)[: len(copies) // 5]
    bad = lambda rs: sum(r["resolved"] is False for r in rs) / len(rs)  # noqa: E731
    return 100 * (bad(top) - bad(copies))


class TestRule(unittest.TestCase):
    def test_split_is_disjoint_and_ordered_by_hash(self):
        dev, hold = rr.split_tasks(f"task-{i}" for i in range(500))
        self.assertEqual((len(dev), len(hold), len(set(dev) & set(hold))), (250, 250, 0))
        self.assertLess(rr.task_hash(dev[-1]), rr.task_hash(hold[0]))

    def test_known_lift(self):
        # 10 runs, 2 reviewed, both wrong; 4 wrong overall: 100% - 40% = 60 points
        runs = [run(i, 11 - i, i not in (0, 1, 5, 6)) for i in range(10)]
        out = rr.primary(runs, [f"t{i}" for i in range(10)], replicates=20)
        self.assertAlmostEqual(out["pooled"]["cost"], 60)
        self.assertAlmostEqual(out["pooled"]["first_input"], -40)
        self.assertAlmostEqual(out["diff"]["first_input"], 100)

    def test_ties_go_to_lower_hash(self):
        runs = [run(i, 1.0, True) for i in range(6)]
        hashes = [rr.task_hash(r["instance_id"]) for r in rr.ranked(runs, "cost")]
        self.assertEqual(hashes, sorted(hashes))

    def test_unsubmitted_runs_are_counted_not_ranked(self):
        runs = [run(i, i + 1, True) for i in range(10)] + [run(10, 99, False, status="LimitsExceeded")]
        out = rr.primary(runs, [f"t{i}" for i in range(11)], replicates=5)
        self.assertEqual(out["models"]["m"]["N"], 10)
        self.assertEqual(out["exit_counts"], {"Submitted": 10, "LimitsExceeded": 1})

    def test_bootstrap_matches_literal_resampling(self):
        rng = random.Random(1)
        runs = [run(i, rng.randint(1, 15), rng.random() < 0.7) for i in range(40)]
        index = {f"t{i}": i for i in range(40)}
        model = rr.Model(runs, index)
        for _ in range(50):
            m = [0] * 40
            for t in rng.choices(range(40), k=40):
                m[t] += 1
            self.assertAlmostEqual(model.lifts(m)[0]["cost"][0], literal_lift(runs, m, index))

    def test_missing_verdict_bounds_match_every_filling(self):
        rng = random.Random(2)
        runs = [run(i, rng.random(), rng.random() < 0.7) for i in range(30)]
        for i in (3, 11, 20):
            runs[i]["resolved"] = None
        index = {f"t{i}": i for i in range(30)}
        model = rr.Model(runs, index)
        for _ in range(20):
            m = [0] * 30
            for t in rng.choices(range(30), k=30):
                m[t] += 1
            filled = []
            for combo in itertools.product((True, False), repeat=3):
                rs = [dict(r) for r in runs]
                for i, v in zip((3, 11, 20), combo):
                    rs[i]["resolved"] = v
                filled.append(literal_lift(rs, m, index))
            worst, best = model.lifts(m)[0]["cost"]
            self.assertAlmostEqual(worst, min(filled))
            self.assertAlmostEqual(best, max(filled))

    def test_verdict_table(self):
        self.assertEqual(rr.verdict([10.1, 20]), "useful")
        self.assertEqual(rr.verdict([-5, 9.9]), "not_useful")
        self.assertEqual(rr.verdict([9, 20]), "inconclusive")
        self.assertEqual(rr.verdict([10, 20]), "inconclusive")

    def test_missing_cost_is_infeasible_and_missing_tokens_only_drop_that_ranking(self):
        tasks = [f"t{i}" for i in range(10)]
        runs = [run(i, i + 1, i > 5) for i in range(10)]
        runs[0]["output"] = None
        out = rr.primary(runs, tasks, replicates=5)
        self.assertEqual(out["infeasible_rankings"], ["output"])
        self.assertNotIn("output", out["diff_ci"])
        runs[0]["cost"] = None
        self.assertEqual(rr.primary(runs, tasks, replicates=5)["verdict"], "infeasible")

    def test_task_effects_remove_pure_difficulty(self):
        # Both models fail and overspend on the same tasks: nothing left within a task
        runs = [run(i, 11 - i, i >= 2, sub=s) for s in "ab" for i in range(10)]
        for s_i, r in enumerate(runs):
            r["cost"] += 0.001 * s_i
        runs[0]["cost"] = 0  # one model skips one hard task, so the effect is identified
        fe = rr.fixed_effects(runs, [f"t{i}" for i in range(10)])
        self.assertGreater(fe["model_effects"]["gap"], 50)
        self.assertAlmostEqual(fe["model_and_task_effects"]["gap"], 0)

    def test_budget_rounds_down(self):
        runs = [run(i, i + 1, True) for i in range(14)]
        self.assertEqual(rr.primary(runs, [f"t{i}" for i in range(14)], 5)["models"]["m"]["k"], 2)

    def test_percentiles(self):
        self.assertEqual(rr.interval(list(range(101))), [5, 95])
        self.assertAlmostEqual(rr.percentile([0, 1], 0.25), 0.25)

    def test_blank_verdict_is_missing(self):
        self.assertIsNone(rr.verdict_from(""))
        self.assertIs(rr.verdict_from("False"), False)

    def test_blank_status_is_infeasible(self):
        runs = [run(i, i + 1, i > 5) for i in range(10)]
        runs[4]["exit_status"] = ""
        self.assertEqual(rr.primary(runs, [f"t{i}" for i in range(10)], 5)["verdict"], "infeasible")

    def test_unpriced_calls_only_warn(self):
        tasks = [f"t{i}" for i in range(10)]
        runs = [run(i, i + 1, i > 5) for i in range(10)]
        before = rr.primary(runs, tasks, 5)
        runs[0]["unpriced"] = 50.0
        self.assertEqual(rr.primary(runs, tasks, 5), before)
        self.assertEqual(rr.zero_priced(runs, tasks), {"m": {"runs": 1, "reviewed_changed": 1}})

    def test_resample_with_nothing_to_review_is_infeasible(self):
        runs = [run(i, i + 1, i > 2) for i in range(5)]
        out = rr.primary(runs, [f"t{i}" for i in range(250)], 200)
        self.assertEqual(out["verdict"], "infeasible")

    def test_rounding_noise_never_earns_a_verdict(self):
        self.assertEqual(rr.verdict([10 + 1e-13, 20]), "inconclusive")
        self.assertEqual(rr.verdict([1, 10 - 1e-13]), "inconclusive")

    def test_missing_verdicts_widen_and_can_block_the_verdict(self):
        tasks = [f"t{i}" for i in range(50)]
        runs = [run(i, 100 - i, i >= 10) for i in range(50)]
        clean = rr.primary(runs, tasks, 300)
        self.assertEqual(clean["verdict"], "useful")
        for i in range(8):
            runs[i]["resolved"] = None
        out = rr.primary(runs, tasks, 300)
        self.assertEqual(out["verdict"], "inconclusive")
        self.assertLess(out["pooled"]["cost"][0], out["pooled"]["cost"][1])
        self.assertLess(out["missing_verdict_cases"]["worst"][0], out["missing_verdict_cases"]["best"][0])
        self.assertEqual(out["pooled_ci"]["cost"][0], out["missing_verdict_cases"]["worst"][0])
        self.assertEqual(out["pooled_ci"]["cost"][1], out["missing_verdict_cases"]["best"][1])

    def test_unidentified_effects_are_null_not_a_crash(self):
        runs = [run(i, i + 1, i > 5, sub=s) for s in "ab" for i in range(10)]
        fe = rr.fixed_effects(runs, [f"t{i}" for i in range(10)])
        self.assertIsNone(fe["model_and_task_effects"]["gap"])
        self.assertIsNone(rr.fixed_effects([], [])["model_effects"]["gap"])

    def test_break_even(self):
        out = rr.break_even({"m": {"k": 50, "N": 250, "F": 75, "C": {"cost": 25}}})
        self.assertEqual(out["W_over_R"]["s=0.5"]["cost_rule"], 4.0)
        self.assertAlmostEqual(out["C_random_expected"], 15)

    def test_midrun_uses_spend_so_far_and_flags_missing_spend(self):
        runs = [run(i, 1, i < 8, spend_10=float(i), calls=12) for i in range(10)]
        tasks = [f"t{i}" for i in range(10)]
        self.assertAlmostEqual(rr.midrun(runs, tasks)["10"]["pooled"], 80)
        runs[0]["spend_10"] = None
        out = rr.midrun(runs, tasks)["10"]
        self.assertEqual((out["pooled"], out["active_runs_without_spend"]), (None, {"m": 1}))

    def test_repriced_ranks_by_list_price(self):
        runs = [run(i, i + 1, i >= 2, repriced=10.0 - i) for i in range(10)]
        out = rr.repriced(runs, [f"t{i}" for i in range(10)], 20)
        self.assertAlmostEqual(out["pooled"], 80)

    def test_prediction_check(self):
        out = {"models": {"m": {"lift": {"cost": -1.0}}}, "pooled": {"cost": [14.0, 25.0]}}
        got = rr.score_prediction({"predicted_lift_points": {"m": 5, "pooled": 15},
                                   "tolerance_points": {"pooled": 7, "per_model": 6}}, out)
        self.assertEqual((got["m"]["within_tolerance"], got["m"]["positive"]), (True, False))
        self.assertEqual((got["pooled"]["within_tolerance"], got["pooled"]["positive"]), (False, True))


class TestDevelopmentData(unittest.TestCase):
    """Point values four separately written programs agreed on, 2026-12-28."""

    def test_agreed_values(self):
        runs = rr.load_development()
        dev, _ = rr.split_tasks(r["instance_id"] for r in runs)
        out = rr.primary(runs, dev, replicates=10)
        for key, want in {"cost": 15.659238936002888, "calls": 13.315559797680892,
                          "output": 17.04430129427953, "total": 16.012980432601527,
                          "first_input": 5.237328505163886}.items():
            self.assertAlmostEqual(out["pooled"][key], want, places=9)
        self.assertEqual(out["exit_counts"]["Submitted"], 2974)
        self.assertEqual(sum(m["C"]["cost"] for m in out["models"].values()), 255)


class TestHoldoutParser(unittest.TestCase):
    @staticmethod
    def traj(cost_in_extra=True, total=0.00084):
        def msg(p, c, cached, cost):
            m = {"role": "assistant", "extra": {"response": {"usage": {
                "prompt_tokens": p, "completion_tokens": c,
                "prompt_tokens_details": {"cached_tokens": cached}}}}}
            if cost_in_extra:
                m["extra"]["cost"] = cost
            return m
        return {"messages": [{"role": "user"}, msg(100, 10, 0, 0.0004), msg(200, 20, 100, 0.00044)],
                "info": {"exit_status": "Submitted", "mini_version": "1.17.2",
                         "model_stats": {"instance_cost": total, "api_calls": 2},
                         "config": {"model_type": "X", "agent": {"step_limit": 250}}}}

    def test_totals(self):
        row, facts, problems = fh.parse_run(GPT, "i", self.traj(), False)
        self.assertEqual((row["cost"], row["calls"], row["output"], row["total"], row["first_input"]),
                         (0.00084, 2, 30, 330, 100))
        self.assertAlmostEqual(row["repriced"], (200 * 1.75 + 100 * 0.175 + 30 * 14) / 1e6)
        self.assertEqual((facts["step_limit"], problems), (250, []))

    def test_no_per_call_cost_keeps_total(self):
        row, _, problems = fh.parse_run(GPT, "i", self.traj(cost_in_extra=False), True)
        self.assertEqual(row["cost"], 0.00084)
        self.assertIn("per-call cost missing", problems)

    def test_zero_cost_with_calls_is_unknown(self):
        row, _, problems = fh.parse_run(GPT, "i", self.traj(total=0), True)
        self.assertIsNone(row["cost"])
        self.assertIn("zero cost with calls", problems)

    def test_openrouter_cost_and_responses_usage(self):
        t = self.traj(cost_in_extra=False)
        for m, cost in zip(t["messages"][1:], (0.0004, 0.00044)):
            u = m["extra"]["response"]["usage"]
            m["extra"]["response"]["usage"] = {
                "input_tokens": u["prompt_tokens"], "output_tokens": u["completion_tokens"],
                "input_tokens_details": u["prompt_tokens_details"], "cost": cost}
        row, _, problems = fh.parse_run(GPT, "i", t, True)
        self.assertEqual((row["total"], row["output"], problems), (330, 30, []))

    def test_single_unpriced_call_is_flagged(self):
        t = self.traj(total=0.0004)
        t["messages"][2]["extra"]["cost"] = 0.0
        row, _, problems = fh.parse_run(GPT, "i", t, True)
        self.assertIn("calls with tokens logged at $0", problems)
        self.assertAlmostEqual(row["unpriced"], (100 * 1.75 + 100 * 0.175 + 20 * 14) / 1e6)

    def test_zero_tokens_do_not_crash(self):
        t = self.traj()
        for m in t["messages"][1:]:
            m["extra"]["response"]["usage"] = {"prompt_tokens": 0, "completion_tokens": 0}
        row, _, problems = fh.parse_run(GPT, "i", t, True)
        self.assertEqual((row["cost"], row["repriced"]), (0.00084, None))
        self.assertIn("list price not positive", problems)

    def test_spend_needs_more_than_t_calls(self):
        t = self.traj()
        t["messages"] = [t["messages"][1]] * 11
        t["info"]["model_stats"] = {"instance_cost": 0.0044, "api_calls": 11}
        row, _, _ = fh.parse_run(GPT, "i", t, True)
        self.assertAlmostEqual(row["spend_10"], 0.004)
        self.assertIsNone(row["spend_20"])
        t["messages"].pop()
        self.assertIsNone(fh.parse_run(GPT, "i", t, True)[0]["spend_10"])

    def test_missing_usage_stays_blank(self):
        t = self.traj()
        del t["messages"][1]["extra"]["response"]
        row, _, problems = fh.parse_run(GPT, "i", t, None)
        self.assertIsNone(row["output"])
        self.assertIsNone(row["repriced"])
        self.assertIn("token usage missing", problems)


class TestRepricingAmendment(unittest.TestCase):
    def test_cached_tokens(self):
        call = lambda u: {"role": "assistant", "extra": {"response": {"usage": u}}}  # noqa: E731
        traj = {"messages": [{"role": "user"}, call({"cached_tokens": 7}), call({})]}
        self.assertEqual(ar.cached_tokens(traj), (7, 1))

    def test_only_kimi_changes(self):
        runs = [run(1, 5, True, sub=ar.KIMI, total=1100, output=100), run(1, 5, True, sub=GPT)]
        kimi, other = ar.reprice(runs, {"t1": 600})
        self.assertAlmostEqual(kimi["repriced"], (400 * 0.6 + 600 * 0.15 + 100 * 2.5) / 1e6)
        self.assertEqual(other, runs[1])


class TestFetchToLoad(unittest.TestCase):
    """The real download path against a fake bucket, then the scorer's own loader."""

    def test_round_trip(self):
        def fake_get(url):
            if url.endswith("report.json"):
                if "missing-verdict" in url:
                    raise RuntimeError(f"{url}: HTTP Error 404: Not Found")
                return json.dumps({"resolved": "wrong" not in url}).encode()
            return json.dumps(TestHoldoutParser.traj()).encode()

        tasks = ["right-1", "wrong-1", "missing-verdict-1"]
        listing = {t: (f"k/{t}.traj.json", "etag", 1) for t in tasks}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(rr, "OUT", Path(d)), \
                mock.patch.object(rr, "require_lock"), \
                mock.patch.object(rr, "split_tasks", return_value=(["dev-only"], tasks)), \
                mock.patch.object(fh.ex, "list_trajs", return_value=listing), \
                mock.patch.object(fh.ex, "get", side_effect=fake_get), \
                mock.patch.object(sys, "argv", ["x", "--cache", str(Path(d) / "cache")]), \
                mock.patch("sys.stdout", new=io.StringIO()):
            fh.main()
            runs = rr.load_holdout()
            with self.assertRaises(SystemExit):  # downloaded once
                fh.main()
        self.assertEqual(len(runs), 9)
        got = {r["instance_id"]: r for r in runs if r["submission"] == GPT}
        self.assertEqual({t: got[t]["resolved"] for t in tasks},
                         {"right-1": True, "wrong-1": False, "missing-verdict-1": None})
        self.assertEqual((got["right-1"]["cost"], got["right-1"]["total"], got["right-1"]["first_input"],
                          got["right-1"]["output"], got["right-1"]["calls"]), (0.00084, 330, 100, 30, 2))


if __name__ == "__main__":
    unittest.main()
