# Review record: objections and answers

For [Does an AI agent's cost tell you which finished answers to check?](when_agents_are_wrong.md), 2026-12-28.

**Who reviewed.** Codex (OpenAI's coding agent) reviewed the plan, the code before the lock, and the finished work. Separate Claude agents attacked the method, reproduced the score and checked the page. No human expert has reviewed it.

## Before the prediction was locked

| # | Raised by | Objection | Answer |
|---|---|---|---|
| 1 | Codex | Ranking a working agent by its final cost uses information from the future. | Accepted. The decision moved to submission, when total cost is known. The claim covers a finished batch, not a live alarm. |
| 2 | Codex | Cost may just be a complicated way of counting tokens. | Accepted. Four simple counts were added at the same review budget. This turned out to be the main qualification. |
| 3 | Codex | Failing to find an effect is not evidence of no effect. | Accepted. Three verdicts, with a minimum useful gain of 10 points set in advance. |
| 4 | Codex | Runs with missing test results could change the ranking if dropped. | Accepted. They stay in, with best and worst cases. One held-out run was affected. |
| 5 | Codex | "Beats the baseline" had no decision rule. | Accepted. Baseline fixed from development data; credit only if the whole 90% interval is above zero. |
| 6 | Power simulation | The test needs a true gain of about 20 points for an 80% chance of "useful". | Disclosed in the prediction, which forecast "inconclusive". |
| 7 | Attack agents, Codex | A run with a blank status would silently shrink the batch. | Fixed. It now makes the test infeasible. None occurred. |
| 8 | Attack agents, Codex | Rounding noise could turn an exact tie into a win. | Fixed with a tolerance of 1e-10 points. |
| 9 | Attack agents | The scorer accepted an uncommitted prediction, so the baseline could be swapped after seeing the data. | Fixed. Prediction, code and downloaded rows must all be committed unchanged. |
| 10 | Codex | A secondary calculation could crash and stop the main result being saved. | Fixed. |
| 11 | Codex | Claude's added rule let list prices veto a test defined on logged cost. | Accepted. The rule was removed and is now only a warning. No run was affected. |
| 12 | Attack agent | "Cost flags hard tasks, not bad runs" is unfair: the rule does catch wrong answers, and one attempt per task can't separate the two. | Accepted. The page says difficulty appears to explain much of the pattern, that the reason can't be established, and that one attempt per task can't separate the two. |
| 13 | Attack agent | The difficulty bands are biased: leaving out the scored model sorts a task by its own result. Shuffled results still gave +3.3 points of the +5.1 in the easy band. | Accepted. The bands stay in the results files and are not used on the page. |

Codex ended the pre-lock review with "AGREE".

## After the holdout was scored

| # | Raised by | Objection | Answer |
|---|---|---|---|
| 14 | Reproduction agent | The repricing check never repriced Kimi, because its cached tokens sit in a field the locked parser didn't read. | Correct, and our error. The locked code and result were left alone. [amend_repricing.py](../snapshots/review_rule/amend_repricing.py) finishes the check, and [both versions](../data/review_rule/repricing_amendment.json) are kept. The verdict stays "useful" (low end 11.6, was 12.1). |
| 15 | Reproduction agents | Cost's lead over output tokens doesn't survive repricing. | Correct. The low end falls from +0.7 to about zero, and its sign changes with the random seed. The page reports the passed test and says not to rely on it. |
| 16 | Reproduction agents | Output tokens were the best simple count on development data but not on the holdout, where total tokens and calls had higher observed gains than output tokens. | Correct. The baseline was not changed. The page leads with total tokens giving almost the same result. |
| 17 | Reproduction agents | Logged cost follows a different, incomplete billing rule for each model. | Disclosed under "The case against". |
| 18 | Reproduction agent | Ten GLM-4.6 runs handed in an empty answer after two calls. They are wrong but cheap, so the rule misses all ten. | Kept, because they were submitted. Counting them is what the plan says. Leaving them out moves the overall gain from 19.5 to 19.9. |
| 19 | Reproduction agents | One interval end differed by more than the 0.4-point allowance (0.43 and 0.47). | Random-draw noise on a statistic that moves in steps. With the published draws, one agent matched every end exactly. No conclusion depends on it. |

## The page

Codex repeated the score from the saved rows with its own code and matched the primary and paired results, including the corrected repricing intervals. It also confirmed the git order, the file hashes and the repricing correction. It then blocked the first draft of the page on four points. A facts reader, a cold reader taking a finance lead's view, and a search for private information also covered that draft.

| # | Raised by | Objection | Answer |
|---|---|---|---|
| 20 | Codex, both readers | "Nobody needs cost data" goes beyond the test: finding no difference doesn't prove two rules are equal. | Accepted. The headline now covers these coding tasks and says total tokens gave almost the same result. |
| 21 | Codex | "Mostly because expensive runs are on hard tasks" claims a cause the comparison can't establish. | Accepted. Reworded as above. |
| 22 | Codex | The money table assumes every check costs the same, but costly cases may take longer to check. | Accepted. Stated beside the table, and now first under "The case against". |
| 23 | Codex | Nobody reviewed the answers, so the rule *selects* wrong answers. It doesn't show that a person would find them. | Accepted. "Found" became "picked" throughout, and the opening says so. |
| 24 | Facts reader, Codex | The draft reported the forecast that came right and left out misses: GLM-4.6's gain and the output-token comparison. | Accepted. All are on the page. |
| 25 | Codex | 197 of 10,556 Kimi calls have no cached-token count and were priced as uncached. | Disclosed on the page. |
| 26 | Cold reader | The page never said when to use the rule or what to do, and didn't explain "90% interval". | Accepted. Both are now near the top. |

Codex then asked for three more wording changes. All were adopted word for word, and its final position was "AGREE".
