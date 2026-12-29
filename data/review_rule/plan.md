# Plan v2: does an AI agent's cost tell you which finished answers to check?

## Question and decision

An agent hands in an answer. Someone can check only 20% of answers before accepting them. **Does choosing the runs that cost the most catch more wrong answers than choosing at random, and does cost add anything beyond simpler counts?**

The decision is made **at submission**, over a batch of finished runs from one model. Total cost is known at that moment, so using it is not look-ahead. This is a batch allocation test, not a live alarm.

A "submitted, unresolved" run is one that handed in an answer the test harness marked unresolved. We make no claim about what the agent believed.

## Data

- **Development:** the 12 v2.0.0 submissions (leave out `gpt-5-2-codex`, a duplicate) on the 250 tasks whose instance ID has the lowest SHA-256 hash.
- **Holdout:** `20251201_mini-v1.17.1_glm-4.6`, `20251210_mini-v1.17.2_kimi-k2-thinking`, `20251211_mini-v1.17.2_gpt-5.2-2025-12-11` on the other 250 tasks.
- **Population:** runs that ended `Submitted`. Limit exits, service errors and timeouts are counted and reported separately, never dropped silently.
- **Already seen:** averages over all 500 tasks for the 12 development models, including that failed tasks cost 1.2 to 2x solved ones. So the direction was previously observed. A difference in averages does not establish that the top 20% is enriched, so the ranking experiment is a prospective holdout test. Holdout per-call costs have never been opened; their published success rates are public.

Outcomes come from the harness `report.json`. For missing harness verdicts, retain ranking positions and compute best- and worst-case lift bounds. Award a definitive verdict only if it survives both bounds. If missing status or expenditure prevents reconstructing the eligible ranking, declare the affected primary test infeasible. No substitutes. The two known missing verdicts (Sonnet 4.5, `django__django-13315` and `django__django-14376`) are outside the development half. Input tokens already include cache reads and writes; never add those again.

## Primary test

Within each model, review the 20% of submitted runs with the highest total cost: `k = floor(0.20 × submitted runs)`, fixed before examining verdicts. Break ties by instance-ID hash.

- **Lift** = share of reviewed runs that are wrong, minus that model's share of all submitted runs that are wrong. The random baseline is exact, not simulated.
- **Minimum useful lift D = 10 percentage points**, which is 1 extra wrong answer caught per 10 checks.
- Pooled estimate = the average of the three models' lifts, equal weight.
- 90% interval by resampling whole tasks, re-ranking inside every replicate.

| Interval | Verdict |
|---|---|
| Lower bound above 10 points | Useful |
| Upper bound below 10 points | Not useful for this decision |
| Otherwise | Inconclusive |

Report whether lift is positive in each model separately. "Inconclusive" is never written up as "cost doesn't work".

## Does cost add anything?

Same rule, same number of reviews, ranking by: number of calls, total output tokens, total tokens, and first-call input length. Report the paired difference between cost and each, with intervals. Select the strongest simple baseline by equal-weight development lift and freeze it before holdout access. Credit cost with incremental value only if the paired task-bootstrap 90% interval for the holdout lift difference lies wholly above zero. Otherwise report incremental superiority unestablished. Report the remaining comparisons descriptively.

## Checks that explain, not decide

- **Difficulty:** repeat within groups of tasks the other models solved at similar rates, and with task and model fixed effects. Other models' results never enter the review rule. One attempt per task means run-to-run variation can't be isolated; say so.
- **Mid-run version (exploratory):** after call 10 and call 20, among runs still active, using only spend to that point.
- **Money:** expected cost = `kR + (F − sC)W`, where `s` is the chance a review prevents the loss. Break-even against no review is `W/R = k/(sC)`. `R`, `W` and `s` are inputs. No savings are measured.

## Order of work

1. Two builders write the development analysis separately, without seeing each other. Codex writes a third in a fresh chat. All three must match, or be settled from the raw files.
2. Simulate power for this exact rule against D, not zero, on development data. Record the true lift needed for an 80% chance of a "Useful" verdict.
3. Write `prediction.json`: rule, code hash, D, predicted lift per model and pooled, and tolerance. Commit it.
4. Only then download the holdout. Check fields first, then score once.
5. Write one page with one chart. A reader who saw none of the work checks each sentence. Codex reviews the code, the result and the page.
6. Record every objection and its answer.

## Not in scope

Vendor pricing research, a workbook, probability calibration, other checkpoints or budgets.

## Limits

$0, public data, tonight. These are coding tasks from a benchmark that models may have seen in training. Nothing is pushed or published.
