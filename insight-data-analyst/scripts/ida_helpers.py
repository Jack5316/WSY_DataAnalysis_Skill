"""Shared helpers for data analysis and audit scripts (same file in insight-data-analyst
and analysis-report-auditor; keep them identical).

Import from an analysis script:

    import sys; sys.path.insert(0, "<skill_dir>/scripts")
    from ida_helpers import *

Every function here exists because a common analysis mistake is easy to make
without it. Prefer these helpers over ad-hoc code.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

CSV_ENCODINGS = ["utf-8-sig", "utf-8", "gb18030", "big5", "shift_jis", "cp1252", "latin1"]


def read_csv_any(path, **kw) -> tuple[pd.DataFrame, str]:
    """Read a CSV trying common encodings. Returns (df, encoding_used).

    latin1 never fails, so it is last; if it is chosen, inspect text columns.
    """
    last = None
    for enc in CSV_ENCODINGS:
        try:
            return pd.read_csv(path, encoding=enc, dtype=str, keep_default_na=False,
                               na_values=[""], **kw), enc
        except (UnicodeDecodeError, UnicodeError) as e:
            last = e
    raise last


def _as_text(df: pd.DataFrame) -> pd.DataFrame:
    """Nullable string dtype: real missing values stay missing (no literal "nan"/"<NA>")."""
    return df.astype("string").astype(object).where(df.notna(), np.nan)


def load_tables(paths, base=None) -> dict[str, pd.DataFrame]:
    """Load CSV / TSV / XLSX / XLS / JSON / Parquet into {name: df}, all columns as text.

    Names are paths relative to `base` (default: common parent), so files with the same
    basename in different folders do not overwrite each other. Excel sheets are
    "relpath::sheet". Only empty cells become missing: a literal "NA" ID stays "NA".
    """
    import os
    paths = [Path(p).resolve() for p in paths]
    if not paths:
        return {}
    base = Path(base).resolve() if base else Path(os.path.commonpath([q.parent for q in paths]))
    out = {}
    for p in paths:
        name = str(p.relative_to(base)) if p.is_relative_to(base) else str(p)
        suf = p.suffix.lower()
        if suf in (".csv", ".txt"):
            out[name], _ = read_csv_any(p)
        elif suf == ".tsv":
            out[name], _ = read_csv_any(p, sep="\t")
        elif suf in (".xlsx", ".xlsm", ".xls"):
            for sh, df in pd.read_excel(p, sheet_name=None, dtype=str, keep_default_na=False,
                                        na_values=[""]).items():
                out[f"{name}::{sh}"] = df
        elif suf == ".json":
            out[name] = _as_text(pd.read_json(p, dtype=False))
        elif suf == ".parquet":
            out[name] = _as_text(pd.read_parquet(p))
    return out


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

def normalize_text(s):
    """NFKC (full-width -> half-width), collapse whitespace, strip. None/NaN stays NaN.

    WARNING: NFKC changes punctuation too, e.g. full-width brackets "（）" become "()".
    After normalising, compare against normalised literals (normalize_text("...")),
    never against the raw spelling, and assert the full set of resulting labels.
    """
    if s is None or (isinstance(s, float) and math.isnan(s)) or s is pd.NA:
        return np.nan
    s = unicodedata.normalize("NFKC", str(s))
    s = re.sub(r"\s+", " ", s).strip()
    return s if s not in ("", "nan", "NaN", "None", "NULL", "null") else np.nan


def normalize_key(s, strip_prefix: str | None = None, drop_float_suffix: bool = True, upper: bool = True):
    """Normalise an ID / join key.

    - full-width -> half-width, remove ALL whitespace
    - "12345.0" -> "12345" (IDs read as float from Excel/CSV)
    - optional regex prefix removal, e.g. strip_prefix=r"^[A-Z]+(?=\\d)"
    Never invent a rule: derive strip_prefix from the profile's pattern list.
    """
    s = normalize_text(s)
    if isinstance(s, float):
        return s
    s = re.sub(r"\s+", "", s)
    if upper:
        s = s.upper()
    if strip_prefix:
        s = re.sub(strip_prefix, "", s)
    if drop_float_suffix:
        s = re.sub(r"^(.*\d)\.0+$", r"\1", s)
    return s if s else np.nan


def canonicalize(series: pd.Series, mapping: dict) -> pd.Series:
    """Map label variants to canonical labels after normalize_text.

    Keys AND outputs are normalised (NFKC), so canonical labels come out in
    normalised form. Unmapped values are kept (normalised); call `report_unmapped`
    with the normalised canonical set to make sure nothing was forgotten.
    """
    norm = series.map(normalize_text)
    m = {normalize_text(k): normalize_text(v) for k, v in mapping.items()}
    return norm.map(lambda v: m.get(v, v))


def report_unmapped(series: pd.Series, canonical: set) -> pd.Series:
    """Value counts of labels that are not in the canonical set (should be empty)."""
    canonical = {normalize_text(c) for c in canonical}
    return series[~series.isin(canonical) & series.notna()].value_counts()


# ---------------------------------------------------------------------------
# Parsing mixed-format values
# ---------------------------------------------------------------------------

def parse_number(s, unit_factors: dict | None = None, na_tokens=(), decimal_comma: bool = False):
    """Parse '5,100元', '4.4k', '12%', '３００' into a float.

    unit_factors maps a suffix/prefix token to a multiplier, e.g.
    {"k": 1000, "w": 10000, "万": 10000, "元": 1, "%": 0.01, "天": 8}.
    Tokens are matched case-insensitively at the end (or start) of the string.
    Returns NaN for empty, for na_tokens (e.g. "面议", "N/A"), or unparseable text.
    Commas: "1,234" / "1,234.5" are thousands separators. A comma that is not a
    thousands separator (e.g. "1,5") returns NaN unless decimal_comma=True
    (then "." is the thousands separator and "," the decimal mark).
    Always count NaNs produced from non-empty input and log them.
    """
    s = normalize_text(s)
    if isinstance(s, float):
        return s
    if s in na_tokens:
        return np.nan
    s = s.replace(" ", "")
    if decimal_comma:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        core = re.sub(r"^[^\d\-+]*|[^\d]*$", "", s)
        if not re.fullmatch(r"[\-+]?\d{1,3}(,\d{3})+(\.\d+)?", core):
            return np.nan
        s = s.replace(",", "")
    factor = 1.0
    for tok, f in sorted((unit_factors or {}).items(), key=lambda kv: -len(kv[0])):
        if s.lower().endswith(tok.lower()):
            s, factor = s[: -len(tok)], f
            break
        if s.lower().startswith(tok.lower()):
            s, factor = s[len(tok):], f
            break
    try:
        return float(s) * factor
    except ValueError:
        return np.nan


def parse_date_mixed(s, excel_serial_range=(20000, 60000), dayfirst=False):
    """Parse dates written as ISO, '2025年04月', '2025/4/1', or Excel serial numbers.

    Returns pd.Timestamp or NaT. Month-only inputs map to the 1st of the month:
    record that precision loss in the cleaning log.
    """
    s = normalize_text(s)
    if isinstance(s, float):
        return pd.NaT
    try:
        if re.fullmatch(r"\d{8}", s):
            return pd.to_datetime(s, format="%Y%m%d", errors="coerce")
        if re.fullmatch(r"\d+(\.\d+)?", s):
            v = float(s)
            if excel_serial_range[0] <= v <= excel_serial_range[1]:  # fractional part = time of day
                return pd.Timestamp("1899-12-30") + pd.Timedelta(days=v)
            return pd.NaT
        m = re.fullmatch(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*日)?", s)
        if m:
            return pd.Timestamp(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
        return pd.to_datetime(s, errors="coerce", dayfirst=dayfirst)
    except (ValueError, OverflowError):
        return pd.NaT


def value_shapes(series: pd.Series, top: int = 15) -> pd.Series:
    """Shape signature counts: digits->9, latin->A, CJK->汉. Reveals mixed formats fast."""
    def shape(v):
        v = str(v)
        v = re.sub(r"[0-9０-９]", "9", v)
        v = re.sub(r"[A-Za-zＡ-Ｚａ-ｚ]", "A", v)
        v = re.sub(r"[一-鿿]", "汉", v)
        return re.sub(r"(.)\1+", r"\1+", v)
    return series.dropna().map(shape).value_counts().head(top)


# ---------------------------------------------------------------------------
# Outliers that are probably typos
# ---------------------------------------------------------------------------

def flag_scale_typos(x: pd.Series, factors=(10, 100, 1000)) -> pd.DataFrame:
    """Flag values that look like the typical value times 10/100/1000 (extra zeros)
    or divided by it (missing zeros / wrong unit).

    Returns a DataFrame [value, suspected_factor, corrected, fitting_factors] for flagged
    rows. suspected_factor is set only when exactly ONE factor fits (unambiguous);
    otherwise the row is extreme but not correctable. Correct only rows the user
    approved at alignment; apply the same policy in every output.
    """
    v = pd.to_numeric(x, errors="coerce")
    q1, q3 = v.quantile([0.25, 0.75])
    iqr = q3 - q1
    lo, hi = q1 - 3 * iqr, q3 + 3 * iqr
    rows = []
    for idx, val in v.items():
        if pd.isna(val) or lo <= val <= hi:
            continue
        fits = [f for f in factors if lo <= val / f <= hi] + [-f for f in factors if lo <= val * f <= hi]
        if len(fits) == 1:  # exactly one factor brings it into range -> unambiguous candidate
            f = fits[0]
            rows.append((idx, val, f, val / f if f > 0 else val * -f, fits))
        else:
            rows.append((idx, val, None, np.nan, fits))
    return pd.DataFrame(rows, columns=["index", "value", "suspected_factor", "corrected", "fitting_factors"]
                        ).set_index("index")


# ---------------------------------------------------------------------------
# Entity / record structure
# ---------------------------------------------------------------------------

def duplicate_report(df: pd.DataFrame, key: str | list) -> dict:
    """Separate exact duplicate rows from same-key rows whose content differs.

    Exact duplicates are export artefacts ONLY if the table's grain cannot hold two
    identical real events (e.g. it has a unique event id / timestamp to the second).
    Otherwise identical rows can be legitimate repeats: decide with the user.
    Same key + different content is either repeated measurement (snapshots,
    multiple events) or a conflict -> needs an explicit rule.
    """
    key = [key] if isinstance(key, str) else key
    exact = int(df.duplicated(keep="first").sum())
    d = df.drop_duplicates()
    per_key = d.groupby(key).size()
    multi = per_key[per_key > 1]
    differing_cols = {}
    if len(multi):
        sub = d[d.set_index(key).index.isin(multi.index)]
        nun = sub.groupby(key).nunique(dropna=False)
        differing_cols = {c: int((nun[c] > 1).sum()) for c in nun.columns if (nun[c] > 1).any()}
    return {
        "rows": len(df),
        "exact_duplicate_rows": exact,
        "unique_keys": int(per_key.size),
        "keys_with_multiple_distinct_rows": int(len(multi)),
        "columns_that_differ_within_key": differing_cols,
    }


def _ordered(df, key, order_col, order_parser, on_missing_order, on_tie):
    key = [key] if isinstance(key, str) else list(key)
    tmp = df.copy()
    nokey = tmp[key].isna().any(axis=1)
    if nokey.any():
        raise ValueError(f"{int(nokey.sum())} rows have a missing entity key: decide (drop / fix) before snapshot selection")
    tmp["_ord"] = tmp[order_col].map(order_parser) if order_parser else tmp[order_col]
    miss = tmp["_ord"].isna()
    if miss.any():
        if on_missing_order == "drop":
            tmp = tmp[~miss]
        else:
            raise ValueError(f"{int(miss.sum())} rows have no usable {order_col}; pass on_missing_order='drop' "
                             f"(and log it) or fix the dates")
    last = tmp.groupby(key)["_ord"].transform("max")
    ties = tmp[tmp["_ord"] == last].groupby(key).size()
    if (ties > 1).any() and on_tie != "last_in_file":
        raise ValueError(f"{int((ties > 1).sum())} entities have several rows at their latest {order_col}; "
                         f"dedupe them first or pass on_tie='last_in_file' (and log it)")
    return tmp.sort_values("_ord", kind="stable"), key


def latest_per_entity(df: pd.DataFrame, key, order_col: str, order_parser=None,
                      on_missing_order: str = "raise", on_tie: str = "raise") -> pd.DataFrame:
    """Keep one row per entity: the latest by order_col (parsed with order_parser).

    Raises on missing keys, unparseable order values and ties at the latest date,
    unless you choose a policy explicitly. Use for repeated snapshots and report
    how many entities had >1 row (see transition_table).
    """
    tmp, key = _ordered(df, key, order_col, order_parser, on_missing_order, on_tie)
    return tmp.groupby(key, as_index=False).tail(1).drop(columns="_ord")


def transition_table(df: pd.DataFrame, key, order_col: str, state_col: str, order_parser=None,
                     on_missing_order: str = "raise", on_tie: str = "raise") -> pd.DataFrame:
    """Crosstab first-state x last-state (actual first/last rows, missing states shown) for
    entities with more than one record."""
    tmp, key = _ordered(df, key, order_col, order_parser, on_missing_order, on_tie)
    first_ord = tmp.groupby(key)["_ord"].transform("min")
    ties = tmp[tmp["_ord"] == first_ord].groupby(key).size()
    if (ties > 1).any() and on_tie != "last_in_file":
        raise ValueError(f"{int((ties > 1).sum())} entities have several rows at their earliest {order_col}")
    n = tmp.groupby(key)["_ord"].transform("size")
    t = tmp[n > 1]
    earliest = t[t["_ord"] == t.groupby(key)["_ord"].transform("min")]
    ends = pd.DataFrame({  # with on_tie="last_in_file", the last row (file order) among tied dates
        "first": earliest.groupby(key).tail(1).set_index(key)[state_col],
        "last": t.groupby(key).tail(1).set_index(key)[state_col],
    }).fillna("<missing>")                      # aligned on the entity key
    return pd.crosstab(ends["first"], ends["last"])


# ---------------------------------------------------------------------------
# Joins
# ---------------------------------------------------------------------------

def join_audit(left: pd.DataFrame, lkey: str, right: pd.DataFrame, rkey: str,
               normalizer=normalize_key, name_l="left", name_r="right", show: int = 8) -> dict:
    """Measure key overlap BEFORE and AFTER normalisation, and list unmatched samples.

    Rule: if unmatched > 0 after normalisation, explain every unmatched group
    (pattern, count) before using the join. Never silently call them 'missing'.
    """
    L, R = left[lkey], right[rkey]
    raw_l, raw_r = set(L.dropna().astype(str)), set(R.dropna().astype(str))
    nl, nr = L.map(normalizer), R.map(normalizer)
    sl, sr = set(nl.dropna()), set(nr.dropna())
    un_l = sorted(sl - sr)
    un_r = sorted(sr - sl)
    raw_unmatched_rows = int((~L.astype(str).isin(raw_r)).sum())
    norm_unmatched_rows = int((~nl.isin(sr)).sum())
    res = {
        f"{name_l}_unique_keys": len(sl),
        f"{name_r}_unique_keys": len(sr),
        "matched_unique_keys": len(sl & sr),
        f"{name_l}_rows_unmatched_raw": raw_unmatched_rows,
        f"{name_l}_rows_unmatched_normalized": norm_unmatched_rows,
        f"{name_r}_rows_unmatched_normalized": int((~nr.isin(sl)).sum()),
        f"raw_shapes_{name_r}_unmatched": value_shapes(R[~nr.isin(sl)]).to_dict(),
        f"{name_l}_keys_not_in_{name_r}": len(un_l),
        f"{name_r}_keys_not_in_{name_l}": len(un_r),
        f"sample_{name_l}_only": un_l[:show],
        f"sample_{name_r}_only": un_r[:show],
        f"raw_shapes_{name_l}_unmatched": value_shapes(L[~nl.isin(sr)]).to_dict(),
    }
    return res


def safe_merge(left, right, on=None, left_on=None, right_on=None, how="left", validate="m:1",
               indicator: str | None = None, allow_null_keys: bool = False, **kw):
    """pd.merge with `validate` on by default, a row-count check and null-key protection.

    - Missing keys never match each other: rows with a null key raise unless
      allow_null_keys=True (then they are kept unmatched, not joined).
    - A left join must not change the number of left rows (fan-out check).
    - indicator: column name for the match status (default "_merge_<right key>"),
      so several merges can be chained.
    """
    lk = [on] if isinstance(on, str) else on or ([left_on] if isinstance(left_on, str) else left_on)
    rk = [on] if isinstance(on, str) else on or ([right_on] if isinstance(right_on, str) else right_on)
    ln, rn = left[lk].isna().any(axis=1), right[rk].isna().any(axis=1)
    if (ln.any() or rn.any()) and not allow_null_keys:
        raise ValueError(f"null join keys: left {int(ln.sum())}, right {int(rn.sum())}; "
                         f"fix them or pass allow_null_keys=True")
    if (ln.any() or rn.any()) and how != "left":
        raise ValueError("allow_null_keys is supported for how='left' only: null-key rows stay, unmatched")
    right = right[~rn]  # right rows without a key cannot be matched by anything (left join)
    indicator = indicator or f"_merge_{'_'.join(map(str, rk))}"
    while indicator in left.columns or indicator in right.columns:
        indicator += "_"
    n = len(left)
    args = dict(on=on, left_on=left_on, right_on=right_on, how=how, validate=validate, indicator=indicator, **kw)
    if ln.any():
        # rows with any null key part are merged against an EMPTY right table: same schema and
        # suffixes, no match possible, key values (including non-null parts) untouched
        tmp = "__row_order__"
        while tmp in left.columns or tmp in right.columns or tmp == indicator:
            tmp += "_"
        lf = left.assign(**{tmp: np.arange(n)})
        parts = [pd.merge(lf[~ln], right, **args), pd.merge(lf[ln], right.iloc[0:0], **args)]
        out = pd.concat(parts, ignore_index=True).sort_values(tmp, kind="stable") \
            .drop(columns=tmp).reset_index(drop=True)
    else:
        out = pd.merge(left, right, **args)
    if how == "left" and len(out) != n:
        raise AssertionError(f"left join changed row count {n} -> {len(out)} (fan-out)")
    return out


# ---------------------------------------------------------------------------
# Statistics guards
# ---------------------------------------------------------------------------

def kish_neff(weights) -> float:
    """Kish effective sample size over INDIVIDUAL weights: (sum w)^2 / sum w^2."""
    w = np.asarray(pd.Series(weights), dtype=float)
    if not np.all(np.isfinite(w)) or (w < 0).any():
        raise ValueError("weights must be finite and >= 0; handle missing/negative weights explicitly first")
    w = w[w > 0]  # zero-weight respondents contribute nothing; report how many there are
    return float(w.sum() ** 2 / (w ** 2).sum()) if len(w) else 0.0


def e_value_or(or_value: float, outcome_prevalence: float, rare_cutoff: float = 0.15) -> dict:
    """E-value for an odds ratio (VanderWeele & Ding 2017).

    If the outcome is common (>15%), OR overstates RR: use RR ~= sqrt(OR).
    Returns the point E-value and which approximation was used.
    """
    if not (0 < outcome_prevalence < 1) or not (or_value > 0 and math.isfinite(or_value)):
        raise ValueError("need 0 < prevalence < 1 and a positive finite OR")
    o = or_value if or_value >= 1 else 1 / or_value
    rr = o if outcome_prevalence <= rare_cutoff else math.sqrt(o)
    return {"rr_used": rr, "e_value": rr + math.sqrt(rr * (rr - 1)),
            "approximation": "rare outcome: RR=OR" if outcome_prevalence <= rare_cutoff else "common outcome: RR=sqrt(OR)"}


def weighted_mean(x, w) -> float:
    """Weighted mean ignoring missing x; weights must be finite and >= 0."""
    x, w = np.asarray(x, dtype=float), np.asarray(w, dtype=float)
    if not np.all(np.isfinite(w)) or (w < 0).any():
        raise ValueError("weights must be finite and >= 0")
    m = ~np.isnan(x) & (w > 0)
    return float((x[m] * w[m]).sum() / w[m].sum()) if m.any() else float("nan")


def worst_case_bounds(observed, n_missing: int, lo: float, hi: float) -> tuple[float, float]:
    """True bounds of a population mean when n_missing values are unknown but lie in [lo, hi]
    (e.g. a 1-5 scale): every missing value at the minimum, then at the maximum."""
    obs = np.asarray(pd.Series(observed).dropna(), dtype=float)
    n = len(obs) + n_missing
    return float((obs.sum() + lo * n_missing) / n), float((obs.sum() + hi * n_missing) / n)


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson interval for a proportion; works for small n and k=0."""
    if n == 0:
        return (np.nan, np.nan)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)


def vif_table(df: pd.DataFrame, cols: list) -> pd.Series:
    """Variance inflation factors. VIF > 5: do not interpret single coefficients of
    those variables; use a joint test or drop/combine them."""
    from statsmodels.stats.outliers_influence import variance_inflation_factor
    from statsmodels.tools.tools import add_constant
    X = add_constant(df[cols].dropna().astype(float))
    return pd.Series({c: variance_inflation_factor(X.values, i) for i, c in enumerate(X.columns) if c != "const"})


# ---------------------------------------------------------------------------
# Fact store: every number in the report comes from here
# ---------------------------------------------------------------------------

class FactStore:
    """Single source of truth for numbers in the deliverables.

    facts = FactStore("work/facts.json")
    facts.rate("signup_rate", k, n, definition="...", denominator="all registered users")
    facts.value("median_price", 41.5, unit="USD", definition="...", fmt="{:,.1f}")
    facts.method("Repeated snapshots: kept the latest per customer_id (n=...)")
    facts.save()

    Templates reference {{signup_rate}}, {{signup_rate.n}}, {{signup_rate.d}}.
    """

    def __init__(self, path):
        # Always start empty: facts.json is rebuilt by every run of analysis.py, so a
        # stale fact from an earlier run can never survive into the report.
        import uuid
        self.path = Path(path)
        self.data = {"run_id": uuid.uuid4().hex[:12], "facts": {}, "methods": []}

    def _put(self, key, rec):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ValueError(f"fact key must be an identifier: {key}")
        if key in self.data["facts"]:
            raise ValueError(f"fact '{key}' recorded twice in one run (silent overwrite of a "
                             f"metric is a classic error): use a distinct key")
        self.data["facts"][key] = rec

    def rate(self, key, numerator, denominator, definition, denominator_def, digits=1, source="", link=None):
        if float(numerator) != int(numerator) or float(denominator) != int(denominator):
            raise ValueError(f"{key}: numerator/denominator must be counts")
        numerator, denominator = int(numerator), int(denominator)
        if denominator <= 0 or not (0 <= numerator <= denominator):
            raise ValueError(f"{key}: need 0 <= numerator <= denominator > 0")
        v = 100.0 * numerator / denominator
        lo, hi = wilson_ci(numerator, denominator)
        self._put(key, {
            "kind": "rate", "value": v, "display": f"{v:.{digits}f}%",
            "n": numerator, "d": denominator, "ci95": [100 * lo, 100 * hi],
            "definition": definition, "denominator_def": denominator_def, "source": source,
            **({"link": list(link)} if link else {}),
        })
        return v

    def value(self, key, value, definition, unit="", fmt="{:,.2f}", source="", n=None, link=None):
        """link=(table_csv, entity_col, entity, metric_col): the renderer checks that this
        cell of the CSV equals the fact (to display precision). Use it for every fact that
        also appears in a claims/report table."""
        disp = fmt.format(value) + (unit if unit else "")
        if len(re.findall(r"\d+(?:\.\d+)?", re.sub(r"[eE][+-]?\d+", "", disp.replace(",", "")))) != 1:
            raise ValueError(f"{key}: display {disp!r} must contain exactly one number; record n etc. as separate facts")
        self._put(key, {"kind": "value", "value": float(value) if value is not None else None,
                        "display": disp, "unit": unit, "n": n, "definition": definition, "source": source,
                        **({"link": list(link)} if link else {})})
        return value

    def count(self, key, value, definition, source="", link=None):
        if float(value) != int(value):
            raise ValueError(f"{key}: count must be an integer, got {value}")
        self._put(key, {"kind": "count", "value": int(value), "display": f"{int(value):,}",
                        "definition": definition, "source": source,
                        **({"link": list(link)} if link else {})})
        return int(value)

    def text(self, key, value, definition, source=""):
        """Non-numeric computed facts, e.g. the name of the top category."""
        self._put(key, {"kind": "text", "value": str(value), "display": str(value),
                        "definition": definition, "source": source})
        return value

    def pvalue(self, key, p, definition, source=""):
        """p-value with conventional display: 'p<0.001' or 'p=0.042'."""
        if not (0 <= p <= 1):
            raise ValueError(f"{key}: p-value out of range: {p}")
        disp = "p<0.001" if p < 0.001 else f"p={p:.3f}"
        self._put(key, {"kind": "pvalue", "value": float(p), "display": disp,
                        "definition": definition, "source": source})
        return p

    def method(self, note: str):
        """Record what the code just did. Call it right after the operation, with numbers
        taken from variables (f-strings), never typed literals."""
        if note not in self.data["methods"]:
            self.data["methods"].append(note)

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2, default=float), encoding="utf-8")


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------

CJK_FONT_NAMES = ["PingFang SC", "Hiragino Sans GB", "Heiti SC", "STHeiti", "Arial Unicode MS",
                  "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei",
                  "SimHei", "WenQuanYi Zen Hei", "WenQuanYi Micro Hei"]


def setup_cjk_font() -> str | None:
    """Configure matplotlib (Agg) to render CJK labels. Returns the font used, or None.

    If None: install a CJK font (e.g. fonts-noto-cjk on Linux) before plotting Chinese labels,
    otherwise labels render as empty boxes.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    names = {f.name for f in font_manager.fontManager.ttflist}
    for n in CJK_FONT_NAMES:
        if n in names:
            plt.rcParams["font.sans-serif"] = [n, "DejaVu Sans"]
            plt.rcParams["axes.unicode_minus"] = False
            return n
    for path in ["/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
                 "/System/Library/Fonts/Hiragino Sans GB.ttc",
                 "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                 "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"]:
        if Path(path).exists():
            font_manager.fontManager.addfont(path)
            n = font_manager.FontProperties(fname=path).get_name()
            plt.rcParams["font.sans-serif"] = [n, "DejaVu Sans"]
            plt.rcParams["axes.unicode_minus"] = False
            return n
    return None


def ident(label, mapping: dict | None = None) -> str:
    """Stable ASCII identifier for a fact key from a group label.

    Distinct labels always give distinct keys: whenever the slug is not exactly the
    label, a short hash of the raw label is appended ("A-B" and "A B" differ).
    Pass a mapping for readable keys.
    """
    import hashlib
    if mapping and label in mapping:
        return mapping[label]
    raw = str(label)
    s = re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_").lower()
    if s != raw or not s[:1].isalpha():
        s = (s if s[:1].isalpha() else "g" + ("_" + s if s else "")) + "_" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:6]
    return s
