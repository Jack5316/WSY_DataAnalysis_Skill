# Analysis recipes

Copy-paste patterns. Replace names in `<...>`. All of them assume:

```python
import sys; sys.path.insert(0, "<skill_dir>/scripts")
from ida_helpers import *
import pandas as pd, numpy as np
facts = FactStore("facts.json")
```

## Clean step skeleton (clean.py)

```python
raw = load_tables(["<file1>", "<file2>"])          # all columns as text
log = []
t = raw["<file>::<sheet>"].copy(); n0 = len(t)

# keys (A6): one normaliser for every table
KEY_PREFIX = r"<pattern from profile hints, or None>"
t["key"] = t["<id col>"].map(lambda v: normalize_key(v, strip_prefix=KEY_PREFIX))

# labels (A8); canonicalize() returns NFKC-normalised labels (A12b)
MAP = {"<variant>": "<canonical>", ...}
t["group"] = canonicalize(t["<label col>"], MAP)
print(t["group"].value_counts())               # look at the actual labels before filtering on them
assert report_unmapped(t["group"], set(MAP.values()) | {"<other canonical>"}).empty

# numbers with units (A9) and typo outliers (A10)
t["amount"] = t["<col>"].map(lambda v: parse_number(v, {"k": 1000, "<unit>": 1}, na_tokens={"<text>"}))
bad = t["<col>"].notna() & t["amount"].isna()
log.append(f"amount: {bad.sum()} non-empty values unparseable: {t.loc[bad, '<col>'].value_counts().head().to_dict()}")
typos = flag_scale_typos(t["amount"])
typos.to_csv("tables/extreme_values.csv")        # evidence for the alignment decision
# suspected_factor is filled only when exactly one factor fits (unambiguous).
# Correct ONLY the rows justified in alignment.md (copy their row ids into APPROVED_ROWS).
APPROVED_ROWS = []                               # from alignment.md, never filled by default
fix = typos.index.isin(APPROVED_ROWS) & typos["suspected_factor"].notna()
t.loc[typos.index[fix], "amount"] = typos.loc[fix, "corrected"]
log.append(f"amount: corrected {int(fix.sum())} approved values; {int((~fix).sum())} extremes left as-is")
# otherwise: keep them, use medians/robust methods, and report a version without them

# duplicates / snapshots (A3–A5)
log.append(str(duplicate_report(t, "key")))
# Set True only if alignment.md records the grain justification (A5) or the user's agreement to drop.
DROP_EXACT_DUPLICATES = False
if DROP_EXACT_DUPLICATES:
    t = t.drop_duplicates()
# Apply separately if alignment.md calls for the latest snapshot per entity.
KEEP_LATEST_SNAPSHOT = False
if KEEP_LATEST_SNAPSHOT:
    t = latest_per_entity(t, "key", "<snapshot date col>", parse_date_mixed)   # raises on NaT / ties: decide
    assert t["key"].is_unique

log.append(f"<table>: {n0} -> {len(t)} rows")
t.to_csv("clean/<table>.csv", index=False)
open("cleaning_log.md", "w").write("\n".join(f"- {x}" for x in log))
```

## Justify a unit factor (A9)

```python
txt = t["<col>"].map(normalize_text)
t["unit"] = txt.str.extract(r"(<unit A>|<unit B>)$")[0].fillna("none")
t["magnitude"] = txt.str.replace(r"(<unit A>|<unit B>)$", "", regex=True).map(parse_number)  # number, unit removed
print(t.groupby(["<type col>", "unit"])["magnitude"].describe()[["count", "25%", "50%", "75%"]])
```

The conversion factor itself must come from metadata (data dictionary, form instructions) or from the user at alignment. Distributions only corroborate it: if the converted values do not line up within each type, the factor or the unit reading is wrong. Record the source of the factor and the comparison table in data_card.md.

## Join with audit

```python
a = join_audit(master, "key", events, "key", normalizer=lambda x: x, name_l="master", name_r="events")
print(a)   # write matched/unmatched into data_card.md
m = safe_merge(master, per_entity, on="key", how="left", validate="1:1")
```

## Events → per-entity features

```python
per = (events.groupby("key")
       .agg(n_events=("event_id", "size"), total=("amount", "sum"), first=("date", "min"))
       .reset_index())
m = safe_merge(master, per, on="key", how="left", validate="1:1")
m["n_events"] = m["n_events"].fillna(0)        # only if absence really means zero (A14)
```

## Group comparison table + facts + claims-ready CSV

```python
rows = []
for g, d in m.groupby("group"):
    k, n = int(d["outcome"].sum()), int(d["outcome"].notna().sum())
    lo, hi = wilson_ci(k, n)
    rows.append({"group": g, "n": n, "rate": 100 * k / n, "ci_lo": 100 * lo, "ci_hi": 100 * hi})
    facts.rate(f"rate_{ident(g)}", k, n, "<outcome definition>", "<who is in the denominator>",
               link=("tables/rate_by_group.csv", "group", g, "rate"))   # renderer checks CSV == fact
tab = pd.DataFrame(rows).sort_values("rate", ascending=False).round(1)   # CSVs render verbatim: round here
tab.to_csv("tables/rate_by_group.csv", index=False)     # used by {{table:...}} and claims.json
k, n = int(m["outcome"].sum()), int(m["outcome"].notna().sum())
facts.rate("rate_all", k, n, "<outcome definition>", "<denominator>")
```

`ident(label, mapping)` (in ida_helpers) turns a group label into a valid fact key.

## Stratified association (C7)

```python
import statsmodels.formula.api as smf
d = m.dropna(subset=["y", "x", "group", "<covariates>"])
facts.count("model_n", len(d), "rows used by the model (listwise)")      # C5
fit = smf.logit("y ~ x + C(group) + <covariates>", data=d).fit(disp=0)
OR = float(np.exp(fit.params["x"])); lo, hi = np.exp(fit.conf_int().loc["x"])
facts.value("or_x", OR, "adjusted odds ratio per +1 x", fmt="{:.2f}")
facts.value("or_x_lo", lo, "95% CI lower", fmt="{:.2f}")
facts.value("or_x_hi", hi, "95% CI upper", fmt="{:.2f}")
# predicted probabilities are easier to read than OR (C3)
for v in [0, 1, 2]:
    p = fit.predict(d.assign(x=v)).mean()
    facts.value(f"pred_x{v}", 100 * p, f"average predicted probability at x={v}", unit="%", fmt="{:.1f}")
# collinearity (C1)
print(vif_table(d, ["x", "<cov1>", "<cov2>"]))
print(fit.wald_test("<cov1> = 0, <cov2> = 0", scalar=True))
# within-stratum direction (C7)
strat = d.groupby(["group", pd.cut(d["x"], [-1, 0, 1, 99])])["y"].mean().unstack()
strat.to_csv("tables/strata.csv")
```

## Snapshot change

```python
tt = transition_table(raw_status, "key", "<date col>", "<status col>", parse_date_mixed)
tt.to_csv("tables/transitions.csv")
```

## Survey representativeness (C8–C9)

```python
pop = master.assign(responded=master["key"].isin(survey_unique["key"]))
rr = pop.groupby("<segment>")["responded"].agg(["sum", "size"])
cells = pop.groupby(["<s1>", "<s2>"]).size().rename("N")
resp = pop[pop.responded].groupby(["<s1>", "<s2>"]).size().rename("n")
c = pd.concat([cells, resp], axis=1).fillna(0)
c["w"] = (c["N"] / c["N"].sum()) / (c["n"] / c["n"].sum()).replace(0, np.nan)
empty = c[c["n"] == 0]                         # report these: they get no weight
sv = survey_unique.join(c["w"], on=["<s1>", "<s2>"])
facts.value("neff", kish_neff(sv["w"]), "Kish effective sample size", fmt="{:.0f}")
```

## Figures

```python
setup_cjk_font()          # returns None -> install a CJK font first
import matplotlib.pyplot as plt
fig, ax = plt.subplots(figsize=(7, 4))
ax.barh(tab["group"], tab["rate"], xerr=[tab["rate"] - tab["ci_lo"], tab["ci_hi"] - tab["rate"]], color="#4C78A8")
ax.axvline(facts.data["facts"]["rate_all"]["value"], ls="--", color="gray")
ax.set_xlabel("<metric> (%)"); ax.set_title("<what the chart shows>")
fig.tight_layout(); fig.savefig("figs/rate_by_group.png", dpi=180); plt.close(fig)
```

Finish with `facts.save()`. `FactStore` starts empty on every run and refuses a key twice, so rerunning analysis.py always rebuilds facts.json from scratch.

## recheck.py receipt

`recheck.py` recomputes headline numbers by another route and writes `recheck.json`. `render_report.py` refuses to export without it.

```python
import json
doc = json.load(open("facts.json")); facts = doc["facts"]
checks = []
def check(name, got, fact_key, tol=1e-9):
    exp = facts[fact_key]["value"]
    checks.append({"name": name, "expected": exp, "got": got, "ok": abs(got - exp) <= tol})
# e.g. count directly from the raw files with a separately written key normaliser
check("rate_all from raw", 100 * k_raw / n_raw, "rate_all")
# also compare each claims table against the facts it should agree with
json.dump({"run_id": doc["run_id"], "checks": checks}, open("recheck.json", "w"), ensure_ascii=False, indent=1)
```

Every entry needs a non-empty name, expected and got values. `ok` must agree with them within `tol` (default 1e-6 relative). The `run_id` ties the receipt to this run of analysis.py.
