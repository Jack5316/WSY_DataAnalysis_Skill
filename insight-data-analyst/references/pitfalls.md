# Pitfall checklist

Each item: what goes wrong → how to detect → what to do. In `selfcheck.md` write one line per item: `A1 PASS — <evidence>` / `FIXED — <what changed>` / `N/A — <why>`.

## A. Data structure and cleaning

**A1 Encoding.** Non-UTF-8 CSV (GBK/GB18030, Big5, Shift-JIS, cp1252) is read as garbage or fails. → Profile `note: encoding=`. → Always pass the detected encoding; check a few text values look right.

**A2 Several tables in one file.** Excel workbooks often hold several sheets with different units of analysis (master list, yearly scores, certificates…). → Profile lists sheets. → Treat each sheet as its own table with its own key and row unit.

**A3 What is one row?** The same key appearing in several rows can mean events (many per entity), snapshots (the same entity measured at several dates), or duplicated exports. Counting rows as entities inflates every count. → Profile `KEY: N repeated values`, `duplicate_report()`. → Decide per table: aggregate events per entity, keep latest snapshot (`latest_per_entity`), or drop exact duplicates. Record the rule.

**A4 Snapshots double counting.** Two reporting rounds stacked in one sheet make transitional states (e.g. "pending") look huge. → Few distinct values in a date/period column + repeated keys. → `transition_table()` to see what changed; analyse the latest state unless the question is about change. Report how many entities had multiple records.

**A5 Exact duplicates vs conflicting duplicates.** Identical rows are export artefacts only when the table's grain cannot contain two identical real records (unique event id, timestamp precise enough). Otherwise they can be legitimate repeats, such as two identical purchases on the same day. The same key with different content is a conflict. → `duplicate_report()` → drop identical rows only with that justification, or with the user's agreement at alignment. For conflicts, define a rule (latest timestamp, most complete) and count how many rows were affected. Describe them correctly in the text ("duplicate export rows", not "resubmissions", unless timestamps/content differ).

**A6 Join-key formats.** IDs with prefixes/suffixes, spaces, full-width digits, leading zeros lost, floats (`123.0`), different case. Rows silently fail to join and are later called "missing" or "no record". → Profile cross-table overlap and `extra_matches_if` hints; `join_audit()` before and after normalisation. → Build one normaliser, apply it to every table, and explain every remaining unmatched key. A group of unmatched keys sharing a pattern is a bug, not missing data.

**A7 Join fan-out.** Joining to a table that is not unique on the key multiplies rows. → `safe_merge(validate="m:1")` raises. → Aggregate or dedupe the right table first.

**A8 Label variants.** The same category written several ways (abbreviations, trailing spaces, full/half width, old/new names) splits one group into several. → Profile `near_duplicate_labels`. → Explicit mapping dict, `report_unmapped()` must be empty. Map using all tables, not only one. When unsure whether two labels are the same thing, ask during alignment.

**A9 Mixed units and formats in one column.** Numbers with units (k, 万, %, currency, hours vs days), text tokens ("negotiable", "N/A"), dates as text, ISO, month-only, or Excel serial numbers. → Profile `unit_tokens`, `MIXED FORMATS`, `Excel serial dates`. → `parse_number(unit_factors=…, na_tokens=…)`, `parse_date_mixed()`. Count values that became NaN from non-empty input and list them. Do not guess unit conversions you cannot justify. The factor must come from metadata (data dictionary, form instructions) or from the user at alignment. Distributions only corroborate it: compare medians and quantiles per type/group after conversion (see analysis-recipes "Justify a unit factor"). If they do not line up, the factor or the unit reading is wrong. Write both the source and the comparison in the data card. If the unit is still ambiguous, ask at alignment whether to report both versions.

**A10 Typo outliers.** Values off by ×10/×100 (extra zero, wrong unit) distort means and regressions. → Profile `extreme values; N would be normal if off by x10`. → Use a documented correction rule if it unambiguously explains the flagged rows and exactly one factor fits. A plausible factor alone is insufficient. If the policy is unclear, show the rows and ask whether to correct, exclude, or keep them and use robust methods. The suggested default is to keep them and also report a version without them. Apply the same policy in every analysis and every report. Never mix "median here, mean with outliers there".

**A11 Subgroups that look like outliers.** A large share of "extreme" values usually means a different subgroup or unit (e.g. two kinds of activity in one column). → Profile says `far from the bulk: probably a different SUBGROUP`. → Compare by type column; analyse subgroups separately.

**A12 Grading / coding schemes mixed.** Two scales in one column (letters vs words, 1–5 vs 1–10). → Value list in profile. → Map to one scale only if the mapping is defensible; otherwise analyse separately and say so. If the text says "merged", the table must show merged categories.

**A12b Normalisation side effects.** NFKC turns full-width punctuation into half-width ("（" → "("). String comparisons written with the raw spelling then silently match nothing. → After any normalisation, print the value counts of every categorical column you filter on, and assert the expected label set. Compare against `normalize_text("<literal>")`.

**A13 Period labels.** Codes like `2024-1`, `Q1`, `FY24` have institution-specific meaning. → Do not translate to calendar dates or seasons unless the data dictionary or the order of events supports it. Write the code as-is or state the assumption.

**A14 Entities present in one table only.** Master list vs activity tables: some entities have no activity (true zero) vs not covered (missing). → Left-join from the master list; decide whether absence means 0 or unknown, and state it.

**A15 Self-reported vs administrative data.** Surveys contain anonymous rows, duplicates, optional IDs and non-response. → Separate: total submissions, identifiable responses, unique respondents. Use unique respondents for anything person-level; never mix rows and people.

## B. Metrics and denominators

**B1 Every rate has a stated denominator.** "X% retained" of whom: all, eligible, those with a known outcome? Different denominators give different headline numbers. → `FactStore.rate(..., denominator_def=...)`. → Pick one per metric name; if two are useful, give them two different names.

**B2 One metric name, one definition across the report.** The same label computed on different populations (raw vs deduped, survey vs registry, all vs subset) in different sections contradicts itself. → Grep facts.json definitions for the same label. → Rename or unify.

**B3 Population totals.** Master list count vs count in an outcome table differ when some entities lack outcomes. → State which is the base; do not switch silently between them.

**B4 Missing values in a metric.** Excluding missing changes the denominator; treating missing as "no" biases it. → Report the missing count; check whether missingness differs by group (compare the exposure among missing vs non-missing); show a sensitivity version (worst case) when it matters.

**B5 Mean vs median.** Skewed or typo-affected numbers: use the median (or trimmed mean) consistently, and name it.

**B6 Small groups.** Rates on tiny n swing wildly. → Show n beside each rate; Wilson CI (`FactStore.rate` stores it). Do not rank groups whose CIs overlap heavily as if the order is meaningful; say "similar".

**B7 Ratios of ratios and percentage points.** Differences of rates are percentage points (pp), not percent. Relative change must say "relative".

**B8 Matching by names/strings.** Matching organisations or products by name: exact vs fuzzy changes counts a lot. → Report both counts; choose one with a stated reason; do not claim manual verification you did not do.

## C. Statistics and inference

**C1 Correlated covariates.** Two strongly related predictors (r > 0.7, VIF > 5) each look non-significant while jointly they matter. → `vif_table()`, a joint Wald test (`model.wald_test("a = 0, b = 0")`), or fit each alone. → Never conclude "X does not matter" from individually non-significant collinear terms.

**C2 Non-significance.** p > 0.05 means the data do not show an effect, not that there is none. Report the estimate and CI.

**C3 Odds ratios vs risk ratios.** With a common outcome (> ~15%), OR overstates RR. Do not phrase OR as "x% more likely". Use predicted probabilities or RR. For E-values use `e_value_or(or, prevalence)`.

**C4 Units of coefficients.** Standardised (per SD) vs raw units: state which; do not compare magnitudes across different units ("project count matters more than grades") unless they are on a common scale.

**C5 Listwise deletion.** Models drop rows with any missing covariate. → Report model N vs analysis N and who was dropped.

**C6 Multiple comparisons.** Many groups × many metrics will produce "significant" differences by chance. → Pre-specify the main comparisons at alignment; label the rest exploratory.

**C7 Confounding and selection.** Differences between groups may be due to composition (mix of subgroups). → Compare within strata (stratified tables, Mantel-Haenszel, regression with group fixed effects); Simpson's paradox check: does the direction hold inside each stratum?

**C8 Weighting.** Post-stratification weights: compute Kish n_eff over individuals (`kish_neff`), not over cells; report empty cells (population groups with no respondents get no weight). A "lower bound" must be a real bound (all non-respondents at the extreme), otherwise call it a scenario and state the assumption.

**C9 Non-response bias.** Compare respondents vs non-respondents on administrative variables; outcome-related non-response biases levels (means, rates) more than relationships.

**C10 Time order.** For "A is associated with B later", check that A happened before B using dates in the data, not assumptions.

**C11 Like-for-like comparisons.** When comparing two sources (self-report vs registry), make category definitions identical before comparing levels (e.g. which statuses count as "placed").

## D. Writing and reporting

**D1 No hand-typed numbers.** All from facts.json placeholders. The linter enforces this.

**D2 Superlatives and universals are claims.** "only", "highest", "lowest", "all", "none", "every group", "below average on all three" → claims.json. Test the claim against the full metric table including the comparison baseline, using the same metrics the text names.

**D3 Method text = code.** For each method sentence, point to the code line that does it. Remove sentences that describe intended but not performed steps (filters, dedup, merges, verification).

**D4 Causal language.** Use "is associated with", "coincides with", unless the design supports causation. Explanations from domain intuition (why a group differs) are hypotheses: put them under "possible explanations to check".

**D5 Headline robustness.** If the headline depends on one definition (denominator, threshold, metric choice), show the alternative and say whether the conclusion survives.

**D6 Rank stability.** Before saying "group X is worst", check the ranking on the alternative definition and the CI overlap.

**D7 Cross-report consistency.** If several reports come from the same data, the same metric name must have the same value and definition in all of them.

**D8 Rounding.** Round only at display (FactStore handles it). Components should visibly add up; if they do not because of rounding, say so.

**D9 Wording that implies wrongdoing.** Describe data problems neutrally ("non-response", "duplicate export rows"), not as manipulation, unless there is evidence.
