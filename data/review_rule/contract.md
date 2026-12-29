# Build contract (fills in details PLAN-v2.md leaves open; the plan wins on any conflict)

Raw inputs, from the repo root: `data/swebench/instances.csv`, `data/swebench/calls.csv.gz`.
Exclude submission `20260219_mini-v2.0.0_gpt-5-2-codex`. 12 submissions remain.

1. **Split.** hash = lowercase hex SHA-256 of the UTF-8 instance_id. Sort the 500 IDs ascending; first 250 = development, rest = holdout tasks. Compute NOTHING relating cost and outcome on the other 250 tasks.
2. **Population.** `exit_status == "Submitted"`. Count every other status separately.
3. **Wrong** = harness `resolved` is `False`. Blank = missing verdict: it keeps its ranking position and counts in N and k. Never use `resolved_details`.
4. **Rankings**, always highest first, ties broken by ascending hash:
   - `cost`: total run cost (`cost_reported`; also confirm it equals the per-call sum within 1e-6)
   - `calls`: number of model calls
   - `output`: summed output tokens (already includes reasoning)
   - `total`: summed input + output tokens (input already includes cache reads and writes)
   - `first_input`: input tokens of the first call (call_idx 0)
5. **Per model:** N submitted, k = floor(0.20*N) computed in integers (N//5), F wrong, C_r wrong among the top k under ranking r. lift_r = C_r/k - F/N. Report points (x100).
6. **Pooled** = plain mean over models of lift_r. **Differences** = pooled lift_cost - pooled lift_r (same k, so baselines cancel).
7. **Bootstrap.** 10,000 replicates. Each draws 250 tasks with replacement from the 250, SAME draw for every model. A task drawn m times contributes m copies of each model's submitted run. Recompute N, k = N//5, the ranking and the lift inside the replicate; copies of one run sit next to each other, so the cutoff may fall inside a group of copies. Interval = 5th and 95th percentiles. Compare across builders within 0.4 points (Monte Carlo error); everything non-random must match exactly.
8. **Missing verdicts.** For a run with r reviewed copies of m, its contribution if wrong is r/k - m/N. Worst case adds min(0, that), best case adds max(0, that), in every replicate. For a difference between rankings the contribution is (r1 - r2)/k. A verdict is definitive only if the worst-case and best-case intervals give the same verdict.
9. **Verdict** (pooled cost lift, points): lower > 10 "useful"; upper < 10 "not_useful"; else "inconclusive".
10. **Strongest simple baseline** = largest pooled development point lift among calls, output, total, first_input.
11. **Difficulty bands (explains, never decides).** For each run, solve rate of the OTHER development models on that task (11 others; a missing verdict is left out of the rate). Bands: `hard` rate < 0.5, `middle` 0.5 <= rate < 0.9, `easy` >= 0.9. Inside each model x band, take the top n//5 by cost; pool within a band by summing reviewed, reviewed-wrong and, for the baseline, sum over models of k_mb*F_mb/n_mb. Band lift = (reviewed-wrong - expected)/reviewed.
12. **Mid-run (exploratory).** At T = 10 and 20: runs with MORE than T calls, whatever their later exit status. Rank by spend over the first T calls. Wrong = resolved is not True. k = n//5, lift as above, pooled = mean over models with k >= 1.

Output JSON, all lifts in points, not rounded:
{"dev_tasks_sha256": sha256 of the 250 dev IDs in hash order joined by "\n",
 "exit_counts": {status: n over the 12 models on dev tasks},
 "models": {submission: {"N":,"k":,"F":,"C":{ranking:n},"lift":{ranking:x},"reviewed_sha256": sha256 of the cost-reviewed IDs sorted alphabetically joined by "\n"}},
 "pooled": {ranking: x}, "pooled_ci": {ranking:[lo,hi]},
 "diff": {baseline: x}, "diff_ci": {baseline:[lo,hi]},
 "strongest_baseline": name, "dev_verdict": "...",
 "bands": {band: {"reviewed":,"reviewed_wrong":,"expected_wrong":,"lift":}},
 "midrun": {"10": {"pooled":x,"eligible":n}, "20": {...}}}
