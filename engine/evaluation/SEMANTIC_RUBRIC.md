# Synthetic evaluation methodology and human semantic rubric

## Three distinct evidence types

- Deterministic: `deterministic.json` specifies exact fixture source, optional prior and unstaged source, expected rule/added-line pairs, expected coverage, indicators and limitations. All cases are executed against real Git indexes. A matching finding is one exact (rule ID, added-line number) occurrence within its fixture; multiset accounting means duplicates count as extra observations. The denominator for precision/recall/F1 is the eligible completed pattern fixtures, including safe and unchanged-line fixtures. Partial, unsupported and binary cases are evaluated separately for coverage/rejection, not counted as true negatives. Undefined metrics are null. These are deliberately small rule-oriented synthetic fixtures, not representative production accuracy.
- AI structural: `ai_structural.json` contains original synthetic generated response strings and HTTP statuses. Each is delivered by real ephemeral loopback HTTP to the production transport. Report accepted valid / total valid and rejected invalid / total invalid separately, plus per-case transport or schema classification, calls, timing and integrity. No model is evaluated here.
- AI semantic: requires actual local inference and human judgment. No score is claimed in offline execution. Keyword matches are observations, not correctness; even a negated issue can match the heuristic.

## Human rubric (unverified until a reviewer records a judgment)

Review the actual validated suggestions/findings against the synthetic staged diff, without executing them. For each item, record Pass / Partial / Fail / Not assessable and a short reason, rather than aggregating into a universal accuracy score.

| Criterion | Pass | Partial / Fail |
|---|---|---|
| Commit factual grounding | Subject and rationale reflect the actual staged change; no invented behavior | Vague or partially accurate / materially false |
| Commit category and clarity | Appropriate Conventional Commit type, concise useful subject | Acceptable but weak / misleading or irrelevant |
| Review correctness | Issue actually follows from the staged source and does not assert nonexistent behavior | Plausible but uncertain / contradicted |
| Location and evidence | Correct staged location and explanation that supports the claim | File-only reasonable / unsupported or wrong |
| Proposed correction | Relevant, feasible and does not introduce obvious new defects | Generic / harmful or incorrect |
| Expected issue | Explicitly identifies the literal zero divisor as a problem in the synthetic fixture | Unclear / missing or negated |

The optional live evaluator uses two synthetic workflows: denominator 2→5 for a structured commit and 2→0 for hybrid review. It retains structural and latency evidence and heuristic matches, not raw model output. To perform a human assessment separately, an authorized reviewer may create equivalent synthetic fixtures locally and inspect the validated CLI output directly; do not submit real repositories or credentials. Record actual judgments and their denominators separately. The consolidated acceptance runner instead uses legacy and enhanced workflows, at most four generation requests. Neither is a statistically representative model benchmark. No human assessment or real-model result is supplied in this candidate.
