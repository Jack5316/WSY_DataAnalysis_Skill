# Proposing insight questions

Goal: questions a decision-maker would care about, that the data can actually answer, with a clear metric.

## Step 1. Infer the context from the data

From the profile and data card, write 3–5 lines:

- what kind of organisation or process produced the data;
- who might use the analysis;
- what decisions it could inform;
- what the outcome variables are: the results someone cares about, such as revenue, completion, retention, satisfaction, failure or time;
- what the levers or exposures are: things that could be changed, such as channel, programme, treatment, policy, product or timing;
- what the segments are: groups to compare.

If several tables share a key, write down which combinations are possible only after joining. The most valuable questions usually need a join.

## Step 2. Generate candidates from these patterns

| Pattern | Template | Typical metric |
|---|---|---|
| Comparison | Which segment does best/worst on the outcome, and is the gap real? | rate/median by segment with n and CI |
| Quantity vs quality | Where does volume look fine but quality lag (or the reverse)? | two metrics per segment, quadrant |
| Funnel / conversion | Where do entities drop out between stages? | stage counts with consistent base |
| Lever → outcome | Is more of X associated with better Y, within segments? | dose–response table, stratified model |
| Change over time | What changed between snapshots / periods, and for whom? | transition matrix, before/after |
| Concentration | Is the outcome driven by a few units (customers, products, partners)? | top-k share, Lorenz |
| Representativeness | Can a survey/sample speak for the whole population? | response rate by known attributes, weighted vs unweighted |
| Data reliability | Do two sources agree about the same fact? | agreement matrix |
| Anomaly | Which units behave unlike their peers? | residual from expected value |
| Heterogeneity | Does a relationship hold in every segment, or reverse somewhere? | stratified effects |

Write 8–12 raw candidates, then keep 5–8.

## Step 3. Screen each candidate

Keep a question only if:

1. **It can be answered:** the needed fields exist, they are joinable (see the join audit), and the sample in each group is adequate.
2. **The metric is unambiguous:** you can write its numerator and denominator now.
3. **It is non-trivial:** the answer is not obvious from one column count, and it could plausibly change a decision.
4. **It is honest about design:** if the question is causal ("does X improve Y"), mark it as association-only unless the data contain a design for causation.

Rank the kept questions by decision value × answerability. Recommend 1–3, and prefer ones that use the joins.

## Step 4. Write questions.md

```markdown
## Q1 <question in plain language>
- Why it matters: <decision it informs>
- Data: <tables.fields>, join on <key>; coverage <matched/total from join audit>
- Metric: <name> = <numerator> / <denominator>; groups: <segments>
- Method: <descriptive / stratified / model>; robustness: <alternative definition>
- Risks: <pitfall IDs from pitfalls.md and how they will be handled>
- Answerable: yes / partly (<limitation>)
```

## Step 5. Resolve the question set

Automatically confirm only questions explicitly named in the user's original request. Cite that wording in alignment.md. If the user gave no specific question, present the 5–8 candidates and ask them to choose 1–3 or approve your recommendation. Wait for their reply and record it in alignment.md. This case cannot use `confirmation: automatic`. Include any other open decisions in the same message. For example:

```
I looked at your data: <one-line description of tables, rows, key>.
Recommended questions:
  1. ...
  2. ...
Also possible: 3. ... 4. ...
Decisions that change the numbers (my default in brackets):
  - <denominator> [default]
  - <dedup/snapshot rule> [default]
  - <outlier policy> [default]
  - <label mapping that is uncertain> [default]
Deliverables: md + pdf + docx + html, audience: <guess>.
Reply "OK" to go with the defaults, or tell me what to change.
```

Keep alignment pending until the reply resolves the open items.
