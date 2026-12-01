---
name: insight-data-analyst
version: 1.1.0
description: |
  Insight Data Analyst. Use when the user hands over data files (CSV / Excel / JSON / Parquet, one or several tables) and wants analysis without a precise question: it profiles the data, proposes insight questions, automatically resolves clear issues and records the evidence, asks the user about ambiguous choices before proceeding, then analyses with built-in guards against common errors (join-key mismatch, snapshot double counting, label variants, mixed units, typo outliers, shifting denominators, unverified superlatives, collinearity, misused effect sizes, weighting mistakes) and delivers the report as Markdown, PDF, Word and HTML. Chinese triggers: 数据分析助手、帮我分析这些数据、看看这些数据能发现什么、提出洞察问题、数据洞察报告、分析后给我 md/pdf/word/html。 Not for classroom ML teaching notebooks (ml-notebook-making / ml-teaching-assistant), model building or feature engineering as the main goal (domain-aware-data-analyst), auditing an existing report (analysis-report-auditor), or a single chart (data-to-chart).
---

# Insight Data Analyst

The user gives data; you find questions worth asking, settle their scope from evidence or the user’s reply, answer them correctly, and deliver md + pdf + docx + html.

The method is built so that an average model still reaches correct results: **scripts do the error-prone parts; every number in the report comes from `facts.json`; every superlative is checked by `claims.json`; the renderer refuses to export when a gate fails.** Do not bypass the scripts with hand-written numbers.

## Load map

| When | Read |
|---|---|
| Step 2: writing the data card | `references/pitfalls.md` §A (data) |
| Step 3: proposing questions | `references/insight-questions.md` |
| Step 5–6: analysis and statistics | `references/pitfalls.md` §B–§C, `references/analysis-recipes.md` |
| Step 7–8: writing and rendering | `references/pitfalls.md` §D, `references/report-writing.md` |

Scripts (run with the user's Python; needs pandas, numpy, openpyxl, matplotlib, statsmodels, python-docx, pandoc, and playwright+chromium or Chrome for PDF; install anything missing before falling back):

- `scripts/profile_data.py` — profile every file, flag traps, check cross-table key overlap.
- `scripts/ida_helpers.py` — import in analysis code: loading, key normalisation, label mapping, unit parsing, mixed dates, typo outliers, duplicate/snapshot handling, join audit, safe merge, Kish n_eff, E-value, Wilson CI, VIF, `FactStore`.
- `scripts/render_report.py` — gates (alignment record, recheck/selfcheck receipts, claims, number/superlative lint), fill template, export the four formats, verify every value/table/figure in each.

## Workdir

Create `<data folder>/analysis_<YYYYMMDD>/` (or a folder the user names). Never modify raw files. Layout:

```
00_profile/        profile.md, profile.json
data_card.md       what the data is + every cleaning decision
questions.md       proposed questions
alignment.md       questions, decisions, evidence and any actual user reply
clean.py           raw -> clean tables (writes clean/*.parquet or csv + cleaning_log.md)
analysis.py        clean -> facts.json, tables/*.csv, figs/*.png
recheck.py         independent recomputation of headline numbers
claims.json        comparisons/superlatives to verify
report_template.md text with {{placeholders}}
deliver/           report.md, report.html, report.docx, report.pdf
```

## Workflow

### 1. Profile (no interpretation yet)

```bash
python3 <skill>/scripts/profile_data.py <data files or folder> --out <workdir>/00_profile
```

Read `profile.md` completely, and read every file it lists under "Documentation files" (readme, data dictionary).

For keys, compare the unique-value count with the expected number of entities, and follow every "would match after …" hint. Raw overlap alone can look perfect while one entity is spelled several ways.

### 2. Data card

Copy `templates/data_card_template.md` to `data_card.md` and fill it:

- what each table is, who produced it, and **the unit of one row** (a person? an event? a snapshot?);
- the entity key of each table and how tables join;
- **one row per FLAG** from the profile with a proposed decision (normalise / map / parse / dedupe / keep latest / exclude / ask user), following `references/pitfalls.md` §A.

Run the join audit (`ida_helpers.join_audit`) for every join you will use. Write the matched and unmatched counts for both sides, rows and keys, into the card. Every unmatched group must have an explanation (a pattern, or "genuinely absent"). Unexplained unmatched keys block the analysis.

### 3. Propose insight questions

Follow `references/insight-questions.md`. Write `questions.md` with 5–8 candidate questions. For each one, give:

- why it is worth asking;
- which tables/fields it needs and whether they support it;
- the exact metric with its numerator and denominator;
- the method;
- the main risk.

Recommend 1–3 questions. Do not report results yet.

### 4. Record decisions and resolve open questions

Copy `templates/alignment_template.md` to `alignment.md`. Record the selected questions, populations and denominators, cleaning rules, comparison baseline, audience and formats. Use the same decisions in the data card.

- **Question selection:** Automatically confirm only questions the user explicitly named in the original request. Quote the wording as the basis. If the user gave no specific question, ask them to choose 1–3 of the 5–8 candidates or approve your recommendation. Keep alignment pending until they reply, then record the reply. This selection cannot use `confirmation: automatic`.
- **Clear from evidence:** If the task, data dictionary or a reproducible check settles an item without a value judgment, make the correction without waiting for a reply and record it. Under “Automatically confirmed items”, write one line per item as `- decision — basis`. Name the field, rule or check that justifies it. For example, trim spaces in an ID when the dictionary defines them as padding. Apply recorded cleaning decisions through `clean.py` in step 5.
- **Needs the user:** If a choice depends on business priorities, the intended audience, a value judgment or two plausible definitions, keep `status: pending`. Ask about the open items together, give the alternatives and say what each would change. For example, if both all enrollees and survey respondents could be the denominator, ask which population the rate should describe. Wait before step 5. A default becomes a decision only if the reply settles it.

When every item is resolved, set the first line to `status: confirmed`. If all items were settled automatically, put `confirmation: automatic` on the second line and leave “User reply (verbatim)” empty. Continue immediately. If the user resolved any items, quote their actual reply there and keep the evidence for the automatic items separately. Never record a recommendation or silence as the user’s reply. Reopen the record if a later scope change introduces a new ambiguity.

### 5. Clean

Write `clean.py` with `ida_helpers`. It must:

- apply exactly the decisions in `data_card.md`;
- print before/after counts for every step;
- write `cleaning_log.md` (rows in, rows out, why).

Check the result:

- each canonical category list has no unmapped variants (`report_unmapped`);
- joins use `safe_merge`;
- one-row-per-entity tables really are unique on the key.

### 6. Analyse

Write `analysis.py`. It reads only the clean outputs and writes:

- `facts.json` through `FactStore`. Every number that will appear in the text is recorded there with its definition, and every rate with its numerator and denominator.
- `tables/*.csv`: one tidy metrics table per comparison, with one row per group, which is what `claims.json` checks against. Column headers are shown verbatim in the report, so name them in the report language from the start; claims refer to the same names.
- `figs/*.png`: matplotlib at 150–200 dpi, with titled axes and units, and a CJK font set when labels are Chinese.
- method notes via `facts.method(...)`, stating what was actually done.

Apply `references/pitfalls.md` §B–§C while writing the code, not afterwards.

### 7. Self-check (before writing prose)

1. **Recheck.** Write `recheck.py`, which recomputes the 3–5 headline numbers by a *different route*: for example from the raw tables with a separate key normaliser, or by counting instead of grouping. Any mismatch is a bug to find, not a rounding issue.
2. **Pitfall checklist.** Go through `references/pitfalls.md` and write one line per item into `selfcheck.md`, in the form `A1 PASS — <evidence>` (or `FIXED` / `N/A`). The evidence must point to a count, a file or a code line. The first line of `selfcheck.md` is `run_id: <run_id from facts.json>`.

**Order after any change:** run analysis.py, then recheck.py, then redo selfcheck.md (with the new run_id), then render. Every analysis run creates a new run_id, so older receipts are refused. Also list every field `clean.py` derives and confirm `analysis.py` uses it. Delete method notes and cleaning text about fields that are not used.
3. **Claims.** Put every comparison or superlative you intend to state into `claims.json` (see `templates/claims_example.json`). That covers "highest", "only", "all groups", "below average" and the like. A claims table must contain every group in the comparison (`expect_rows` pins the count). A `rows` filter needs a `scope` text, which is printed with the claim.

You do not write the claim sentence yourself. `render_report.py` generates the asserting part from the verified predicate and the table values, for example "电子商务的对口率在各专业中最低（60.6%）". You can only add a neutral `prefix` or `suffix`, which must not contain group names, digits, placeholders or comparison words. Give `metric_label`, `unit`, `digits` and `group_noun` so the sentence reads naturally. `metric_label` is a noun phrase without a leading "的", for example "签约就业率". When a reference is a fact, set `ref_label` to the name the sentence should use; otherwise the fact's definition is printed. If a table label differs from the name you want in the sentence, map it with `labels`. Sentences are generated in Chinese; for a report in another language, extend `make_sentence()` in render_report.py first.

`render_report.py` refuses to export unless all three receipts are in place:
- `recheck.json` exists and all its checks passed (format in `references/analysis-recipes.md`);
- `selfcheck.md` mentions every pitfall ID from A1 to D9;
- `selfcheck.md` contains no FAIL, TODO or PENDING lines.

### 8. Write and render

Copy `templates/report_template.md`, write the prose following `references/report-writing.md`, then:

```bash
python3 <skill>/scripts/render_report.py --workdir <workdir> --lint-only   # iterate until clean
python3 <skill>/scripts/render_report.py --workdir <workdir>               # md, html, docx, pdf
```

Fix every error rather than suppressing it.

- Years followed by 年/届/级 and "95% 置信区间"-style confidence levels pass automatically.
- Other non-result numbers (scale labels, thresholds named in the question, IDs) go in `{{lit:...}}`.
- `ok-number` is never allowed for a number computed from the data, including join counts, row counts and profile counts. Record those with `facts.count()`.
- An `ok-number` / `ok-superlative` comment silences the **whole line**. Put such a sentence on its own line, and give the reason.
- Use `facts.pvalue()` for p-values (it shows `p<0.001`).
- For "X and Y are the only …" claims, use `"entities": [...]`.

Review every causal-wording warning and every hand-written comparison warning ("高于", "更低" and so on). A comparison between groups must become a claim. A comparison between two facts must show both numbers. Record how each warning was resolved under D2/D4 in selfcheck.md.

A word the lint flags but that makes no claim ("每个专业内部", "所有比较均为关联") can be wrapped as `{{ok:每个}}`. This exempts only that span, not the whole line.

The renderer then verifies four things:

- all four files exist;
- every used fact appears in every format;
- images are embedded;
- every claim passed.

Exit code 0 is required.

### 9. Deliver

Open the PDF and the HTML once to look at them: render the first page to an image, or open it in a browser. Check that there are no missing glyphs, broken tables, or figures that are cut off.

Reply with:

- the direct answer to each aligned question, in one or two sentences each;
- the four file paths;
- the key caveats;
- the decisions that were applied.

Keep `facts.json`, the scripts and `selfcheck.md` in the workdir for reproducibility.

## Hard rules

- No result numbers before the alignment is confirmed. Profiling counts are allowed.
- Every reported number comes from `facts.json` via a placeholder. No number is typed by hand.
- When a fact also appears in a table, record it with `link=(csv, entity_col, entity, metric)` so the renderer checks they agree.
- Method notes (`facts.method`) are written by the code step that did the work, with numbers from variables.
- Every rate states its denominator. Within one report, one metric name has one definition.
- Superlatives and "only/all/none" statements go through `claims.json`.
- Method text describes what the code did. If the code does not filter, deduplicate or weight, the text must not say it does.
- Association is not causation. Causal verbs need a design that supports them; otherwise write "is associated with".
- A non-significant result means "not shown", not "no effect".
- Explanations not backed by the data are labelled as hypotheses for follow-up.
- If a step cannot be done (missing tool, unreadable file), say so in the reply. Do not silently drop a format or a table.
