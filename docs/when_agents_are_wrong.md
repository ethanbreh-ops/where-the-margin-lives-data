# Does an AI agent's cost tell you which finished answers to check?

Date: 2026-12-28. Public data only, with nothing spent on data or AI runs.

**Yes, on these coding tasks. Picking the costliest 20% of finished answers put about 20 more wrong ones in front of a reviewer per 100 checks than picking at random. Ranking by total tokens gave almost the same result.**

The 90% interval is 13 to 27. That is the likely range for the average of these three AI models on similar tasks, so one model can fall outside it. We set 10 as the minimum useful gain before downloading the test runs. "Wrong" means the answer failed the benchmark's automatic tests. No person reviewed the answers, so we don't know how many errors a reviewer would catch or fix.

- **When to use it:** you have a finished batch of coding answers, can't check them all, and don't know which tasks were hard.
- **What to do:** take one model at a time, rank its answers by total tokens or by cost, and check the top 20%.
- **When not to:** to stop a run part-way, or as evidence about work other than coding.

![Extra wrong answers picked per 100 checks, by ranking rule](when_agents_are_wrong.svg)

## What we tested

Each model attempted the same coding tasks from a public benchmark, SWE-bench Verified. We built the rule on 12 models and 250 tasks. We committed the rule, the code and a forecast. Only then did we download three other runs on 250 different tasks and score them once.

| Test run | Answers | Picked | Known wrong among picked | Known wrong overall | Gain, in points |
|---|---|---|---|---|---|
| GLM-4.6 | 249 | 49 | 36 (73%) | 111 (45%) | +29 |
| Kimi K2 Thinking | 244 | 48 | 25 (52%) | 82 (34%) | +18 |
| GPT-5.2 | 250 | 50 | 22 (44%) | 82 (33%) | +11 |

One point is one more wrong answer per 100 checks than random picking would give. Gains are calculated before rounding.

- **All three gains are positive.** Together, 147 picks held 83 wrong answers. Random picks would average 54.
- **Most wrong answers are still missed.** The 83 are 30% of the 275 known wrong answers.
- **Our forecast was only partly right.** We predicted 15.7 points overall and for each model. The overall gain, Kimi and GPT-5.2 fell within the tolerances we had set, but GLM-4.6 did not. We also expected the result to be too uncertain to call useful, and expected cost not to beat output tokens. Both were wrong under the locked rule.
- **One GLM-4.6 answer has no test result.** It was among those picked. If it was wrong, GLM's gain is 31, not 29. The conclusion is the same either way.
- **Seven more runs hit a spending limit** and never handed in an answer, so they are not in the table.

## Does cost beat simpler counts?

**Cost and total tokens performed almost identically here.** The evidence for an advantage over output tokens depends on how cost is measured.

- **Total tokens:** level with cost (difference 0.0 points, 90% interval −2.7 to +4.1).
- **Number of calls:** cost is 2.1 points ahead, but the interval includes zero (−2.0 to +7.5).
- **Output tokens:** this was the comparison we fixed in advance, because output tokens did best on the first 12 models. On logged cost, cost passed: 5.5 points ahead (0.7 to 10.3). But the cost logs had gaps. When we recalculated all three models at list price, the lead fell to 3.5 points and the bottom of the interval was approximately zero. We don't rely on that lead.
- **Size of the first request:** the weakest rule, with a gain of 9 points and an interval that includes zero (−1 to 18).

The main result holds at list price: a gain of about 18 points (12 to 26). We corrected this check after scoring, and the [review record](when_agents_are_wrong_review.md) explains why. Where Kimi's log had no cached-token count (197 of 10,556 calls), we priced the input as uncached.

## Why it might work

**Task difficulty appears to explain much of the pattern.** On the first 12 models, picked answers were wrong 20 points more often than the answers not picked. (That is a different comparison from the headline 20.) When we compared models on the same task, the gap shrank to −3 points, give or take about 2. The three test runs showed a similar drop, from 25 points to −1, but with much more uncertainty.

So if you already know which tasks are hard, cost may add little. These comparisons can't establish the reason. Each model tried each task only once, so an unlucky run looks the same as a task that is hard for that model.

## What it means for money

Let R be the cost of one check, W the loss from a wrong answer that gets through, and s the chance that a check prevents that loss. Compared with checking nothing, the rule breaks even when W/R equals checks ÷ (s × wrong answers picked).

| Chance a check prevents the loss | Break-even W/R, costliest 20% | Break-even W/R, random 20% |
|---|---|---|
| 100% | about 1.8 | about 2.7 |
| 50% | about 3.5 | about 5.4 |
| 25% | about 7.1 | about 10.8 |

For example, if a check costs $50 and always prevents the loss, checking the costliest 20% breaks even when a wrong answer costs about $90. Random checking needs about $135.

**This assumes every check costs the same and never introduces an error.** The costliest runs may also take longest to check. If so, the advantage shrinks or disappears. The table uses the three test runs, where 37% of answers were wrong. If a smaller share of the answers selected for review is wrong, break-even is higher. We did not measure review time or savings.

## The case against

1. **Hard answers may cost more to check.** We counted checks, not reviewer hours.
2. **Models may have seen these tasks in training.** Remembered tasks could be both cheap and right, which would make cost look more useful than it is on new work. We can't measure that here, and the test tasks share the problem.
3. **The logged cost isn't the true bill.** GLM's log charged nothing for reused (cached) input, Kimi's gave no discount for it, and GPT-5.2's left out visible output on calls that used reasoning.
4. **The tasks were new, but the model families weren't.** GPT-5.2 is the same underlying model as one of the first 12.
5. **We had already seen that failed tasks cost more on average** for the first 12 models, so the direction was no surprise. The test was of the 20% rule and the size of the gain.
6. **This is not a live alarm.** A version that ranks runs part-way through could be scored on only one test run, and gave no clear answer.

## Check it yourself

- **Order of work:** the git history shows the prediction (`c370651`), then the download (`6e260f0`), then the score (`8501ac1`). The commits were made on our own machine, so the timestamps are not independent proof.
- **Independent checks:** four separately written programs matched on the first 12 models. Two more reproduced every test-run count from the raw files, and Codex reproduced the score from the saved rows.
- **Plan and prediction:** [plan](../data/review_rule/plan.md), [prediction](../data/review_rule/prediction.json).
- **Results:** [first 12 models](../data/review_rule/development.json), [test runs](../data/review_rule/holdout.json), [list-price check](../data/review_rule/repricing_amendment.json).
- **Code:** [snapshots/review_rule/](../snapshots/review_rule/).
- **Objections and answers:** [review record](when_agents_are_wrong_review.md).
