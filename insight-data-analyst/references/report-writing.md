# Writing the report

## Language and audience

Write in the user's language. Tables, axis labels and fact definitions should be in that language too. For a non-technical audience, keep the statistics in the Robustness and Methods sections and use plain sentences in Findings.

## Structure (templates/report_template.md)

1. **Answer first.** One paragraph per aligned question. Each paragraph gives the direct answer, the key number and what the number is a share of.
2. **Data and definitions.** Name the populations and the decisions and their sources recorded in alignment.md.
3. **Findings.** Each heading is a full sentence that states the finding. Under it, give the evidence and one figure or table. Show n beside rates.
4. **Robustness.** Report the alternative definition, the within-segment check, the sensitivity to missing data, and whether the conclusion survives each.
5. **Limitations.** Cover design (association only), coverage, missing data and measurement.
6. **Next steps.** List concrete checks. Put explanations that the data do not prove here, labelled as hypotheses.
7. **Methods** (`{{methods}}`) and **Definitions** (`{{definitions}}`). These are inserted from facts.json. That does not prove they match the code: each method note must be written by the code step that performs it (call `facts.method()` right after the operation), and selfcheck.md item D3 must point to that code line.

## Sentences

- Use "A is associated with B" and "A coincides with B". Use causal verbs only if the design supports causation.
- A difference in rates is in percentage points (pp). A relative change says "relative".
- For a non-significant result, write "no clear difference was found (estimate, CI)". Do not write "has no effect".
- Do not compare coefficients measured in different units.
- Describe data problems neutrally.
- Every method sentence must be something the code did.
- Every superlative or comparison between groups goes through `{{claim:id}}`, which generates the sentence from the verified predicate, including "only", "all", "every", "none", "first", "last", "highest" and "lowest". This applies to the conclusion paragraph too.
- When a group is ranked on several metrics, list which metrics. Do not summarise as "worst overall" unless a claim verifies it.

## Before rendering, reread the draft as a sceptic

- Does each headline still hold under the other reasonable denominator?
- Is any group called extreme when its CI overlaps with others?
- Does any sentence describe a filter, merge or check that is not in clean.py / analysis.py?
- Is the same metric name used with two different numbers anywhere?
