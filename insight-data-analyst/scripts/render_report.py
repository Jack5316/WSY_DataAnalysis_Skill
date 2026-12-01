#!/usr/bin/env python3
"""Fill a report template from facts.json, verify claims, lint, and export md/html/docx/pdf.

Usage:
    python3 render_report.py --workdir <workdir> \
        [--template report_template.md] [--facts facts.json] [--claims claims.json] \
        [--alignment alignment.md] [--out deliver] [--formats md,html,docx,pdf] [--title "..."]

All relative paths resolve against --workdir. Exit code != 0 means: do not deliver.

Template placeholders
    {{key}}            fact display value (e.g. 48.1%)
    {{key.n}} {{key.d}} numerator / denominator of a rate fact
    {{key.def}}        definition text; {{key.den}} denominator definition
    {{key.ci}}         95% CI of a rate, e.g. 44.2–52.0%
    {{lit:2025}}       a literal number that is NOT a computed result (years, IDs, scale labels)
    {{table:tables/x.csv}}           markdown table from a CSV, values verbatim (round in analysis.py)
    {{table:tables/x.csv|cols=a,b|max=20}}  column subset / disclosed truncation (>60 rows needs max=)
    {{fig:figs/x.png|caption}}       figure
    {{claim:id}}       a comparison/superlative sentence verified by claims.json
    {{methods}}        bullet list of method notes recorded with FactStore.method()
    {{definitions}}    appendix table of every fact used: definition and denominator
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
CSS = HERE.parent / "templates" / "report.css"

PH = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
# digits are found regardless of adjacent CJK text ("共计123人" must be caught)
NUM = re.compile(r"(?<![A-Za-z0-9_.#/\\-])[-+]?\d[\d,]*(?:\.\d+)?\s*%?(?![A-Za-z0-9_])")
SUPERLATIVE = re.compile(
    r"(唯一|仅有|只有|最高|最低|最大|最小|最多|最少|最差|最好|最强|最弱|最快|最慢|第一|首位|末位|倒数|垫底|居首|居末|名列|排名第|排第|之最"
    r"|无一例外|无一|没有一[个人]|没有任何|全部|所有|每个|每一|各个都|均高于|均低于|都高于|都低于|一律|从未|总是|始终"
    r"|\bonly\b|\bhighest\b|\blowest\b|\blargest\b|\bsmallest\b|\bbest\b|\bworst\b|\bmost\b|\bleast\b"
    r"|\btop\b|\bbottom\b|\bfirst\b|\blast\b|\branks?\b|\ball\b|\bevery\b|\beach\b|\bnone\b|\bno one\b"
    r"|\balways\b|\bnever\b|\bunique\b)",
    re.I)
CAUSAL = re.compile(r"(导致|造成|使得|决定了|促进|提升了|降低了|归因于|证明|\bcaus\w*|\bleads? to\b|\bdrives?\b|\bresults? in\b|\bbecause\b|\bproves?\b)", re.I)
YEARISH = re.compile(r"(?<!\d)(19|20)\d{2}(?=\s*(年|届|级|学年|财年|年度))")
CN_NUM_ERR = re.compile(r"([二三四五六七八九两几]成|[一二三四五六七八九十两几]+倍|[一二三四五六七八九十]+分之[一二三四五六七八九十]+|[二三四五六七八九十两几]+(?:个|名|人|家|所|项)(?:专业|组|城市|地区|学院|门店|产品|类|群体)?)")
DATEISH = re.compile(r"(?<![\d.])(\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?|\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?)(?![\d.%])")
CONFLEVEL = re.compile(r"(?<!\d)(90|95|99)\s*%\s*(置信|CI\b|confidence|区间)", re.I)
OK_NUMBER = "<!-- ok-number"
OK_SUPER = "<!-- ok-superlative"


class RenderError(Exception):
    pass


# ---------------------------------------------------------------------------
# Claims
# ---------------------------------------------------------------------------

def _cmp(a, op, b):
    return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b, "==": a == b, "!=": a != b}[op]


def resolve_ref(x, facts: dict) -> float:
    """A reference value: a number, or "fact:<key>" to use a computed fact (preferred)."""
    if isinstance(x, str) and x.startswith("fact:"):
        return float(facts[x[5:]]["value"])
    return float(x)


COMPARATIVE = re.compile(r"(高于|低于|超过|不及|领先|落后|多于|少于|大于|小于|胜过|优于|劣于|更高|更低|更多|更少|更好|更差"
                         r"|\bhigher\b|\blower\b|\bmore\b|\bless\b|\bexceeds?\b|\bahead\b|\bbehind\b|\bbetter\b|\bworse\b)", re.I)
HIGH_WORDS = re.compile(r"(最高|最大|最多|最好|最强|第一|居首|首位|名列前茅|\bhighest\b|\blargest\b|\bmost\b|\bbest\b|\btop\b|\bfirst\b)", re.I)
LOW_WORDS = re.compile(r"(最低|最小|最少|最差|最弱|垫底|末位|倒数第一|\blowest\b|\bsmallest\b|\bleast\b|\bworst\b|\bbottom\b|\blast\b)", re.I)


def _fmt(v, digits) -> str:
    return f"{float(v):,.{digits}f}"


def _fmt_ref(v) -> str:
    """A threshold typed by the author is shown as written (40 -> 40, 0.5 -> 0.5)."""
    v = float(v)
    return f"{int(v):,}" if v == int(v) else f"{v:,}"


def _join(names: list) -> str:
    return names[0] if len(names) == 1 else "、".join(names[:-1]) + "和" + names[-1]


def _ref_text(ref, facts, c, unit, digits):
    if isinstance(ref, str) and ref.startswith("fact:"):
        f = facts[ref[5:]]
        return f"{c.get('ref_label') or f.get('definition', ref[5:])}（{f['display']}）", [f["display"]]
    return _fmt_ref(ref) + unit, []


def make_sentence(c: dict, t: pd.DataFrame, facts: dict) -> tuple[str, list]:
    """Build the asserting sentence (Chinese) from the verified predicate and the table values.
    metric_label is a noun phrase without a leading 的 (e.g. "签约就业率")."""
    ec, op = c["entity_col"], c["op"]
    labels = c.get("labels", {})
    nm = lambda e: str(labels.get(e, e))
    d, unit = int(c.get("digits", 1)), c.get("unit", "")
    lab = c.get("metric_label", c.get("metric", ""))
    noun = c.get("group_noun", "组")
    val = lambda e, m: _fmt(t.set_index(ec).loc[e, m], d) + unit
    ent = str(c.get("entity", ""))
    words = {">": "高于", "<": "低于", ">=": "不低于", "<=": "不高于", "==": "等于", "!=": "不等于"}
    if op in ("max", "min"):
        v = val(ent, c["metric"])
        return f"{nm(ent)}的{lab}在各{noun}中{'最高' if op == 'max' else '最低'}（{v}）", [v]
    if op == "rank":
        v = val(ent, c["metric"])
        order = "从高到低" if c.get("order", "desc") == "desc" else "从低到高"
        return f"{nm(ent)}的{lab}在各{noun}中{order}排第 {int(c['k'])} 位（{v}）", [v]
    if op in ("gt", "lt"):
        v = val(ent, c["metric"])
        w = "高于" if op == "gt" else "低于"
        if "ref_entity" in c:
            r = str(c["ref_entity"])
            rv = val(r, c["metric"])
            return f"{nm(ent)}的{lab}（{v}）{w}{nm(r)}（{rv}）", [v, rv]
        rt, rv = _ref_text(c["ref"], facts, c, unit, d)
        return f"{nm(ent)}的{lab}（{v}）{w}{rt}", [v] + rv
    parts, vals = [], []
    for x in c["conditions"]:
        rt, rv = _ref_text(x["ref"], facts, x, unit, d)
        both = "都" if op == "all_rows_meet" else ""
        parts.append(f"{x.get('metric_label', x['metric'])}{both}{words[x['op']]}{rt}")
        vals += rv
    conds = "，且".join(parts)
    if op == "only_entity_meeting":
        ents = [nm(str(e)) for e in c.get("entities", [ent] if ent else [])]
        return f"{len(t)} 个{noun}中，只有{_join(ents)}的{conds}", vals
    if op == "all_rows_meet":
        return f"全部 {len(t)} 个{noun}的{conds}", vals
    return f"{len(t)} 个{noun}中，没有一个{noun}的{conds}", vals


def check_claim(c: dict, wd: Path, facts: dict) -> tuple[bool, str]:
    """Verify the predicate, then generate the sentence that asserts it."""
    ok, why = _check_claim(c, wd, facts)
    if ok:
        try:
            c["_sentence"], c["_values"] = make_sentence(c, c["_table"], facts)
        except Exception as e:
            return False, f"could not build the sentence: {type(e).__name__}: {e}"
    return ok, why


STATCLAIM = re.compile(r"(显著|统计学意义|有意义的差异|置信|p\s*[<=>]|\bsignifican\w*|\bp-value\b|\bconfiden\w*)", re.I)
NEGATION = re.compile(r"(并非|不是|并不|未必|没有|不能|并未|否认|相反|\bnot\b|\bno\b|\bnever\b|\bisn't\b|\bwasn't\b|\bdoesn't\b)", re.I)
UNIT_OK = re.compile(r"[%‰A-Za-z\u4e00-\u9fff/·]{0,6}")


def _author_fields(c: dict) -> list:
    """(field, value, allow_negation) for every author string interpolated into the claim."""
    out = [("prefix", c.get("prefix", ""), False), ("suffix", c.get("suffix", ""), False),
           ("ref_label", c.get("ref_label", ""), True),
           ("scope", c.get("scope", ""), True), ("metric_label", c.get("metric_label", ""), True),
           ("group_noun", c.get("group_noun", ""), True)]
    out += [(f"conditions[{i}].{k}", x.get(k, ""), True)
            for i, x in enumerate(c.get("conditions", [])) for k in ("metric_label", "ref_label")]
    out += [(f"labels[{k}]", v, True) for k, v in c.get("labels", {}).items()]
    return out


def validate_claim_fields(c: dict, entities: list) -> str | None:
    """Author strings may only name things; they cannot carry numbers, comparisons or negation."""
    unit = str(c.get("unit", ""))
    if not UNIT_OK.fullmatch(unit) or SUPERLATIVE.search(unit) or COMPARATIVE.search(unit):
        return f"unit {unit!r} must be a short unit token (e.g. %, 元, 人), nothing else"
    for name, val, neg_ok in _author_fields(c):
        v = str(val)
        if re.search(r"\d", v) or PH.search(v):
            return f"{name} may not contain digits or placeholders"
        if SUPERLATIVE.search(v) or COMPARATIVE.search(v):
            return f"{name} may not contain comparison or superlative words"
        if STATCLAIM.search(v):
            return f"{name} may not make statistical claims (significance etc.): state them in the text with a p-value fact"
        if not neg_ok and NEGATION.search(v):
            return f"{name} may not contain negation"
        if re.search(r"[;；。!！?？]", v) and name not in ("prefix", "suffix"):
            return f"{name} must be a name, not a sentence"
    labels = {str(k): str(v) for k, v in c.get("labels", {}).items()}
    names = [labels.get(str(e), str(e)) for e in entities]
    if len(set(names)) != len(names):
        return "labels make two groups share one name"
    for k, v in labels.items():
        if v != k and v in [str(e) for e in entities]:
            return f"label for {k!r} is the name of another group ({v!r})"
    for name, val, _ in _author_fields(c):
        if name.startswith("labels"):
            continue
        hit = [n for n in names if n and n in str(val)]
        if hit and name not in ("scope",):
            return f"{name} may not contain group names {hit}"
    return None


def _check_claim(c: dict, wd: Path, facts: dict) -> tuple[bool, str]:
    """Evaluate one claim against a metrics table. Returns (ok, explanation).

    Guards: table must be non-empty with unique entities; metric values must be
    numeric and complete; ties fail unless allow_ties; a "rows" filter needs a
    "scope" text (rendered with the claim); max/min wording must match the op.
    """
    ec = c["entity_col"]
    t = pd.read_csv(wd / c["table"], dtype={ec: str}, keep_default_na=False, na_values=[""])
    if "rows" in c:  # restricted comparison population must be disclosed
        if not str(c.get("scope", "")).strip():
            return False, "claim uses 'rows' filter but has no 'scope' text to disclose the restriction"
        want = [str(x) for x in c["rows"]]
        absent = sorted(set(want) - set(t[ec]))
        if absent:
            return False, f"rows requested in the comparison are not in the table: {absent}"
        t = t[t[ec].isin(want)]
    if t.empty:
        return False, "comparison table is empty"
    c["_names"] = [str(c.get("labels", {}).get(e, e)) for e in t[ec]]
    bad = validate_claim_fields(c, list(t[ec]))
    if bad:
        return False, bad
    refs = [(c.get("ref"), c.get("ref_label"))] + [(x.get("ref"), x.get("ref_label")) for x in c.get("conditions", [])]
    for r, has_label in refs:   # the definition is printed exactly when this reference has no label
        if isinstance(r, str) and r.startswith("fact:") and not has_label:
            fd = str(facts.get(r[5:], {}).get("definition", ""))
            if re.search(r"\d", fd) or PH.search(fd) or SUPERLATIVE.search(fd) or COMPARATIVE.search(fd) \
                    or NEGATION.search(fd) or STATCLAIM.search(fd):
                return False, f"definition of {r} is printed in the claim and must be a plain name (no digits/comparisons/negation)"
    if t[ec].duplicated().any():
        return False, f"entities not unique in {c['table']}[{ec}]: {list(t.loc[t[ec].duplicated(), ec])}"
    if "expect_rows" in c and len(t) != int(c["expect_rows"]):
        return False, f"expected {c['expect_rows']} groups in the comparison, table has {len(t)}"
    metrics = [c["metric"]] if "metric" in c else []
    metrics += [cond["metric"] for cond in c.get("conditions", [])]
    for m in metrics:
        v = pd.to_numeric(t[m], errors="coerce")
        if v.isna().any():
            return False, f"metric {m} has missing/non-numeric values for {list(t.loc[v.isna(), ec])}"
        if not np.isfinite(v.to_numpy(dtype=float)).all():
            return False, f"metric {m} has infinite values (division by zero?) for {list(t.loc[~np.isfinite(v), ec])}"
        t[m] = v
    c["_table"] = t
    op = c["op"]
    if op == "rank" and c.get("order", "desc") not in ("desc", "asc"):
        return False, "order must be exactly \"desc\" (1 = highest) or \"asc\" (1 = lowest)"
    if "text" in c:
        return False, "claims no longer take free 'text': the sentence is generated; use prefix/suffix for context"
    ent = str(c.get("entity", ""))
    ents = [str(x) for x in c.get("entities", [ent] if ent else [])]
    if op in ("max", "min", "rank", "gt", "lt", "only_entity_meeting"):
        if not ents:
            return False, "claim needs 'entity' or 'entities'"
        for e in ents:
            if e not in set(t[ec]):
                return False, f"entity '{e}' not in {c['table']}[{ec}]"
    if op in ("max", "min"):
        m = c["metric"]
        s = t.set_index(ec)[m]
        target = s.max() if op == "max" else s.min()
        winners = list(s[s == target].index)
        ok = winners == [ent] or bool(c.get("allow_ties") and ent in winners)
        return ok, f"{op} of {m} = {target} at {winners}; claimed {ent}"
    if op == "rank":
        m = c["metric"]
        s = t.set_index(ec)[m]
        asc = c.get("order", "desc") == "asc"
        better = (s < s[ent]).sum() if asc else (s > s[ent]).sum()
        tied = int((s == s[ent]).sum()) - 1
        r = int(better) + 1
        if tied and not c.get("allow_ties"):
            return False, f"{ent} is tied with {tied} other group(s) on {m}: rank is not unique"
        return r == int(c["k"]), f"{ent} rank {r} by {m} ({c.get('order', 'desc')}); claimed {c['k']}"
    if op in ("gt", "lt"):
        m = c["metric"]
        s = t.set_index(ec)[m]
        ref = s[str(c["ref_entity"])] if "ref_entity" in c else resolve_ref(c["ref"], facts)
        ok = s[ent] > ref if op == "gt" else s[ent] < ref
        return bool(ok), f"{ent} {m}={s[ent]} {op} ref {ref}"
    if op in ("only_entity_meeting", "all_rows_meet", "no_row_meets"):
        if not c.get("conditions"):
            return False, "claim needs at least one condition"
        mask = pd.Series(True, index=t.index)
        for cond in c["conditions"]:
            mask &= _cmp(t[cond["metric"]], cond["op"], resolve_ref(cond["ref"], facts))
        hits = list(t.loc[mask, ec])
        if op == "only_entity_meeting":  # "entity": one, or "entities": [..] for "X and Y are the only ..."
            return sorted(hits) == sorted(ents), f"rows meeting all conditions: {hits}; claimed only {ents}"
        if op == "all_rows_meet":
            return bool(mask.all()), f"rows failing: {list(t.loc[~mask, ec])}"
        return not hits, f"rows meeting: {hits}"
    return False, f"unknown op {op}"


# ---------------------------------------------------------------------------
# Template filling
# ---------------------------------------------------------------------------

def md_table(path: Path, cols=None, max_rows=None) -> str:
    """CSV -> markdown table. Values are shown exactly as written in the CSV (round/format
    in analysis.py; identifiers such as "001" keep their zeros). Tables longer than 60 rows
    need an explicit max=N, and truncation is disclosed under the table."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    if cols:
        missing = [c for c in cols if c not in df.columns]
        if missing:
            raise RenderError(f"{path.name}: columns not found {missing}")
        df = df[cols]
    total = len(df)
    if max_rows is None and total > 60:
        raise RenderError(f"{path.name} has {total} rows: add |max=N to show the first N (disclosed) "
                          f"or write a shorter summary table")
    note = ""
    if max_rows is not None and total > max_rows:
        df = df.head(max_rows)
        note = f"\n\n*（仅显示前 {max_rows} 行，共 {total} 行；完整表见 `{path.name}`）* <!-- ok-number -->"
    esc = lambda v: str(v).replace("|", "\\|")
    head = "| " + " | ".join(map(esc, df.columns)) + " |"
    sep = "|" + "|".join("---" for _ in df.columns) + "|"
    rows = ["| " + " | ".join(esc(v) for v in r) + " |" for r in df.itertuples(index=False)]
    return "\n".join([head, sep, *rows]) + note


def fill(template: str, facts: dict, methods: list, claims: dict, wd: Path, out_assets: Path, errors: list,
         used: set, rendered: dict) -> str:
    """Replace placeholders. `rendered` collects what must be visible in every output:
    {"values": [...strings...], "tables": n, "figs": [asset names]}."""
    def rep(m):
        tok = m.group(1)
        if tok.startswith("lit:"):
            return tok[4:]
        if tok.startswith("ok:"):          # a word/phrase the lint flags but that makes no claim
            return tok[3:]
        if tok.startswith("table:"):
            parts = [x.strip() for x in tok[6:].split("|")]
            path, cols, mx = parts[0], None, None
            for x in parts[1:]:
                if x.startswith("max="):
                    mx = int(x[4:])
                elif x:
                    cols = [c.strip() for c in (x[5:] if x.startswith("cols=") else x).split(",")]
            p = wd / path
            if not p.exists():
                errors.append(f"table not found: {path}")
                return ""
            try:
                md = md_table(p, cols, mx)
            except RenderError as e:
                errors.append(str(e))
                return ""
            if mx is not None:  # the disclosed full table is delivered next to the report
                fname = re.sub(r"[^\w.-]+", "__", path)
                full = out_assets.parent / "tables" / fname
                full.parent.mkdir(parents=True, exist_ok=True)
                src = rendered["copied"].setdefault(fname, str(p.resolve()))
                if src != str(p.resolve()):
                    errors.append(f"two different tables map to deliver/tables/{fname}")
                    return ""
                shutil.copy2(p, full)
                md = md.replace(f"完整表见 `{p.name}`", f"完整表见 `tables/{fname}`")
            shown = pd.read_csv(p, dtype=str, keep_default_na=False)
            if cols:
                shown = shown[cols]
            if mx is not None:
                shown = shown.head(mx)
            rendered["cells"] += [str(v) for v in shown.to_numpy().ravel() if str(v).strip()]
            rendered["grids"].append([list(map(str, shown.columns))] + [list(map(str, r)) for r in shown.to_numpy()])
            rendered["tables"] += 1
            return "\n\n" + md + "\n\n"
        if tok.startswith("fig:"):
            path, _, cap = tok[4:].partition("|")
            p = wd / path.strip()
            if not p.exists():
                errors.append(f"figure not found: {path}")
                return ""
            out_assets.mkdir(parents=True, exist_ok=True)
            name = re.sub(r"[^\w.-]+", "__", path.strip())      # unique per source path
            shutil.copy2(p, out_assets / name)
            rendered["figs"].append(name)
            return f"\n\n![{cap.strip()}](assets/{name})\n\n"
        if tok.startswith("claim:"):
            cid = tok[6:]
            if cid not in claims:
                errors.append(f"claim not defined in claims.json: {cid}")
                return ""
            c = claims[cid]
            if not c.get("_ok"):
                errors.append(f"claim FAILED, rewrite or remove: {cid}: {c.get('_why')}")
                return ""
            # the asserting part is generated from the verified predicate; the author only adds
            # neutral context before/after it (no group names, numbers, placeholders or comparisons)
            for part in ("prefix", "suffix"):
                x = str(c.get(part, ""))
                bad = []
                if PH.search(x) or re.search(r"\d", x):
                    bad.append("placeholders/digits")
                if SUPERLATIVE.search(x) or COMPARATIVE.search(x):
                    bad.append("comparison words")
                names = [n for n in c.get("_names", []) if n and n in x]
                if names:
                    bad.append(f"group names {names}")
                if bad:
                    errors.append(f"claim {cid}: {part} may not contain {', '.join(bad)}")
                    return ""
            rendered["values"] += c.get("_values", [])
            txt = f"{c.get('prefix', '')}{c['_sentence']}{c.get('suffix', '')}"
            if c.get("rows"):
                txt += f"（比较范围：{c['scope']}）"
            return txt
        if tok == "methods":
            return "\n".join(f"- {x}" for x in methods) or "- (no method notes recorded)"
        if tok == "definitions":
            return "__DEFINITIONS__"
        key, _, attr = tok.partition(".")
        if key not in facts:
            errors.append(f"unknown fact: {tok}")
            return f"[[{tok}]]"
        f = facts[key]
        used.add(key)
        if attr == "":
            out = f["display"]
        elif attr in ("n", "d"):
            v = f.get(attr)
            if v is None:
                errors.append(f"fact {key} has no {attr}")
                return ""
            out = f"{int(v):,}"
        elif attr == "def":
            return f.get("definition", "")
        elif attr == "den":
            return f.get("denominator_def", "")
        elif attr == "ci":
            lo, hi = f.get("ci95", [None, None])
            if lo is None:
                errors.append(f"fact {key} has no CI")
                return ""
            out = f"{lo:.1f}–{hi:.1f}%"
        else:
            errors.append(f"unknown attribute: {tok}")
            return ""
        rendered["values"].append(out)
        return out

    return PH.sub(rep, template)


def definitions_table(facts: dict, used: set) -> str:
    rows = ["| 指标 | 数值 | 定义 | 分母 / 样本 |", "|---|---|---|---|"]
    for k in sorted(used):
        f = facts[k]
        den = f.get("denominator_def", "")
        if f.get("kind") == "rate":
            den = f"{den}（n={int(f['d']):,}）"
        elif f.get("n"):
            den = f"{den} n={int(f['n']):,}".strip()
        rows.append(f"| {k} | {f['display']} | {f.get('definition','')} | {den} |")
    return "\n".join(rows)


# ---------------------------------------------------------------------------
# Lint
# ---------------------------------------------------------------------------

def lint(template: str, facts: dict | None = None) -> tuple[list, list]:
    errors, warnings = [], []
    in_code = False
    for i, line in enumerate(template.splitlines(), 1):
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code or line.strip().startswith("<!--") and line.strip().endswith("-->") and "ok-" not in line:
            continue
        bare = PH.sub("", line)
        bare = re.sub(r"!\[[^\]]*\]\([^)]*\)|\]\([^)]*\)", "", bare)  # link/image targets
        bare = re.sub(r"<!--.*?-->", "", bare)
        stripped = re.sub(r"^\s*(#+\s*)?(\d+[.)、]\s*)?", "", bare)  # heading / list numbering
        stripped = YEARISH.sub("", stripped)
        stripped = DATEISH.sub("", stripped)
        stripped = CONFLEVEL.sub("", stripped)
        if OK_NUMBER not in line:
            nums = NUM.findall(stripped)
            if nums:
                errors.append(f"line {i}: hard-coded number(s) {nums} -> use a fact placeholder, "
                              f"{{{{lit:...}}}} for non-results, or append '{OK_NUMBER}: reason -->'")
        if OK_SUPER not in line:
            sup = SUPERLATIVE.findall(stripped)
            if sup:
                errors.append(f"line {i}: superlative/universal word(s) {sorted(set(sup))} outside a verified claim -> "
                              f"use {{{{claim:id}}}} or append '{OK_SUPER}: reason -->'")
        cn = CN_NUM_ERR.findall(stripped)
        if cn and OK_NUMBER not in line:
            errors.append(f"line {i}: Chinese-numeral quantity {cn} -> use a fact (e.g. a rate) instead of a rounded word")
        fact_refs = [m.group(1) for m in PH.finditer(line)
                     if not re.match(r"(claim|lit|ok|table|fig|methods|definitions)\b", m.group(1))]
        evidence = [r for r in fact_refs if r.endswith(".ci")
                    or (facts or {}).get(r.split(".")[0], {}).get("kind") == "pvalue"]
        if STATCLAIM.search(stripped) and not evidence:
            errors.append(f"line {i}: statistical claim {sorted(set(STATCLAIM.findall(stripped)))} without test evidence on "
                          f"the same line: show a p-value fact (facts.pvalue) or a {{{{rate.ci}}}} next to it")
        cmpw = COMPARATIVE.findall(stripped)
        if cmpw:
            warnings.append(f"line {i}: comparison {sorted(set(cmpw))} written by hand: if it compares groups, "
                            f"use a claim; if it compares two facts, check both numbers are shown")
        cau = CAUSAL.findall(stripped)
        if cau:
            warnings.append(f"line {i}: causal wording {sorted(set(cau))}: allowed only if the design supports causation")
    return errors, warnings


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def run(cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RenderError(f"{' '.join(map(str, cmd))}\n{r.stderr[-2000:]}")
    return r


def export(md_path: Path, out: Path, formats: list, title: str) -> dict:
    res = {}
    if not shutil.which("pandoc"):
        raise RenderError("pandoc not found: install it (e.g. brew install pandoc / apt-get install pandoc)")
    meta = ["--metadata", f"title={title}", "--resource-path", str(out)]
    html = out / "report.html"
    if "html" in formats or "pdf" in formats:
        run(["pandoc", str(md_path), "-o", str(html), "--standalone", "--embed-resources", "--toc",
             "--css", str(CSS), *meta], out)
        res["html"] = str(html)
    if "docx" in formats:
        docx = out / "report.docx"
        ref = HERE.parent / "templates" / "reference.docx"
        extra = ["--reference-doc", str(ref)] if ref.exists() else []
        run(["pandoc", str(md_path), "-o", str(docx), "--toc", *extra, *meta], out)
        res["docx"] = str(docx)
    if "pdf" in formats:
        pdf = out / "report.pdf"
        html_to_pdf(html, pdf)
        res["pdf"] = str(pdf)
    if "html" not in formats and html.exists():
        html.unlink()
    return res


def html_to_pdf(html: Path, pdf: Path):
    """Chromium (Playwright) first, then a local Chrome binary. CJK-safe because the browser
    uses system fonts."""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page()
            pg.goto(html.resolve().as_uri())
            pg.pdf(path=str(pdf), format="A4", print_background=True,
                   margin={"top": "18mm", "bottom": "18mm", "left": "16mm", "right": "16mm"})
            b.close()
        return
    except Exception as e:  # fall through to Chrome CLI
        err = e
    for exe in ("google-chrome", "chromium", "chromium-browser",
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if shutil.which(exe) or Path(exe).exists():
            run([exe, "--headless", "--disable-gpu", f"--print-to-pdf={pdf}", "--no-pdf-header-footer",
                 html.resolve().as_uri()], html.parent)
            return
    raise RenderError(f"no PDF engine: install playwright (pip install playwright && playwright install chromium) "
                      f"or Chrome. playwright error: {err}")


# ---------------------------------------------------------------------------
# Verification of outputs
# ---------------------------------------------------------------------------

def text_of(path: Path) -> str:
    suf = path.suffix
    if suf == ".md":
        return path.read_text(encoding="utf-8")
    if suf == ".html":
        import html as _html
        return _html.unescape(re.sub(r"<[^>]+>", " ", path.read_text(encoding="utf-8")))
    if suf == ".docx":
        import docx
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts += [c.text for c in row.cells]
        return "\n".join(parts)
    if suf == ".pdf":
        if shutil.which("pdftotext"):
            return subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True).stdout
        from pypdf import PdfReader
        return "\n".join(p.extract_text() or "" for p in PdfReader(str(path)).pages)
    return ""


def _norm_cell(x) -> str:
    import html as _html
    return re.sub(r"\s+", "", _html.unescape(re.sub(r"<[^>]+>", "", str(x))).replace("\\|", "|"))


def html_tables(h: str) -> list:
    out = []
    for tb in re.findall(r"<table.*?</table>", h, re.S):
        rows = []
        for tr in re.findall(r"<tr.*?</tr>", tb, re.S):
            rows.append([_norm_cell(c) for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)])
        out.append(rows)
    return out


def check_grids(expected: list, actual: list, fmt: str) -> list:
    """Each expected table must appear, in order, with identical cells in identical positions."""
    probs, j = [], 0
    for k, g in enumerate(expected):
        want = [[_norm_cell(c) for c in row] for row in g]
        while j < len(actual) and actual[j] != want:
            j += 1
        if j == len(actual):
            probs.append(f"{fmt}: table #{k + 1} (header {g[0][:4]}) not found with the same cells and layout")
            j = 0
        else:
            j += 1
    return probs


def verify_outputs(files: dict, rendered: dict) -> list:
    """Every rendered value, table and figure must be present in every format."""
    problems = []
    norm = lambda s: re.sub(r"\s+", "", s)
    n_figs, n_tables = len(rendered["figs"]), rendered["tables"] + 1  # +1 definitions table
    for fmt, p in files.items():
        p = Path(p)
        if not p.exists() or p.stat().st_size == 0:
            problems.append(f"{fmt}: missing or empty")
            continue
        txt = norm(text_of(p))
        missing = sorted({v for v in rendered["values"] if norm(v) not in txt})
        if missing:
            problems.append(f"{fmt}: rendered values not found in output text: {missing[:10]}")
        missing_cells = sorted({v for v in rendered["cells"] if norm(v) not in txt})
        if missing_cells:
            problems.append(f"{fmt}: table cells not found in output text: {missing_cells[:10]}")
        if fmt == "html":
            h = p.read_text(encoding="utf-8")
            if h.count("data:image") < n_figs:
                problems.append(f"html: expected {n_figs} embedded images, found {h.count('data:image')}")
            if h.count("<table") < n_tables:
                problems.append(f"html: expected {n_tables} tables, found {h.count('<table')}")
            problems += check_grids(rendered["grids"], html_tables(h), "html")
        if fmt == "docx":
            import docx
            d = docx.Document(str(p))
            if len(d.inline_shapes) < n_figs:
                problems.append(f"docx: expected {n_figs} images, found {len(d.inline_shapes)}")
            if len(d.tables) < n_tables:
                problems.append(f"docx: expected {n_tables} tables, found {len(d.tables)}")
            grids = [[[_norm_cell(c.text) for c in r.cells] for r in t.rows] for t in d.tables]
            problems += check_grids(rendered["grids"], grids, "docx")
        if fmt == "pdf" and n_figs:
            from pypdf import PdfReader
            n = sum(len(pg.images) for pg in PdfReader(str(p)).pages)
            if n < n_figs:
                problems.append(f"pdf: expected {n_figs} images, found {n}")
    return problems


# ---------------------------------------------------------------------------
# Gates
# ---------------------------------------------------------------------------

ALL_FORMATS = ["md", "html", "docx", "pdf"]


def _section(text: str, title_regex: str) -> str:
    m = re.search(rf"^##\s*{title_regex}.*?$(.*?)(?=^##\s|\Z)", text, re.M | re.S | re.I)
    return m.group(1) if m else ""


def check_alignment(path: Path) -> tuple[list, list]:
    """Returns (errors, required_formats). The record must be complete, not just say confirmed."""
    if not path.exists():
        return [f"alignment gate: {path.name} missing"], ALL_FORMATS
    raw = path.read_text(encoding="utf-8")
    text = re.sub(r"```.*?```", "", raw, flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    errs = []
    lines = text.strip().splitlines()
    first = lines[0].strip() if lines else ""
    if not re.fullmatch(r"status:\s*confirmed", first):
        errs.append("alignment gate: the FIRST line of alignment.md must be 'status: confirmed'")
    automatic = len(lines) > 1 and lines[1].strip() == "confirmation: automatic"
    reply = _section(text, r"User reply")
    has_reply = any(l.lstrip("> ").strip() for l in reply.splitlines() if l.strip().startswith(">"))
    evidence = _section(text, r"Automatically confirmed items")
    items = [line.strip() for line in evidence.splitlines() if line.strip()]
    if automatic and not items:
        errs.append("alignment gate: automatic confirmation needs evidence")
    for item in items:
        if not re.fullmatch(r"[-*]\s+\S.*?\s+—\s+\S.*", item):
            errs.append("alignment gate: each automatic item needs a '- decision — basis' entry")
            break
    if automatic and has_reply:
        errs.append("alignment gate: remove 'confirmation: automatic' when recording a user reply")
    if not automatic and not has_reply:
        errs.append("alignment gate: '## User reply (verbatim)' has no quoted reply")
    qs = _section(text, r"Confirmed questions")
    if not re.search(r"^\s*(\d+[.)]|[-*])\s*\S", qs, re.M):
        errs.append("alignment gate: '## Confirmed questions' lists no question")
    dec = _section(text, r"Confirmed decisions")
    filled_rows = [l for l in dec.splitlines() if l.strip().startswith("|") and not re.match(r"^\|\s*-", l.strip())]
    filled_rows = [l for l in filled_rows[1:] if len(l.split("|")) > 3 and l.split("|")[2].strip()]
    if not filled_rows:
        errs.append("alignment gate: '## Confirmed decisions' has no row with a filled 'value' column")
    fm = re.search(r"^\s*-\s*formats:\s*(.+)$", text, re.M | re.I)
    req = [f.strip().lower() for f in re.split(r"[,，/ ]+", fm.group(1)) if f.strip()] if fm else ALL_FORMATS
    req = ["docx" if f in ("word", "doc") else f for f in req]
    return errs, req


def check_receipts(wd: Path, facts_path: Path, run_id: str) -> list:
    """recheck.json must exist with all checks passing; selfcheck.md must cover every pitfall ID."""
    errs = []
    rj = wd / "recheck.json"
    if not rj.exists():
        errs.append("receipt: recheck.json missing (recheck.py must write {\"checks\": [{\"name\",\"expected\",\"got\",\"ok\"}]})")
    else:
        try:
            checks = json.loads(rj.read_text(encoding="utf-8"))["checks"]
            if not checks:
                errs.append("receipt: recheck.json has no checks")
            rec = json.loads(rj.read_text(encoding="utf-8"))
            if rec.get("run_id") != run_id:
                errs.append(f"receipt: recheck.json run_id {rec.get('run_id')!r} != facts.json run_id {run_id!r}: "
                            f"rerun recheck.py after analysis.py")
            for c in checks:
                miss = [k for k in ("name", "expected", "got", "ok")
                        if c.get(k) is None or (isinstance(c.get(k), str) and not c[k].strip())]
                if miss:
                    errs.append(f"receipt: recheck entry {c.get('name') or '?'} has empty {miss}")
                    continue
                if "tol" in c:
                    try:
                        float(c["tol"])
                    except (TypeError, ValueError):
                        errs.append(f"receipt: recheck {c['name']} has a non-numeric tol")
                        continue
                try:
                    e, g = float(c["expected"]), float(c["got"])
                    if not (math.isfinite(e) and math.isfinite(g)):
                        errs.append(f"receipt: recheck {c['name']} has non-finite expected/got")
                        continue
                    tol = float(c.get("tol", 1e-6 * max(1.0, abs(e))))
                    if not (math.isfinite(tol) and tol >= 0):
                        errs.append(f"receipt: recheck {c['name']} has an invalid tol")
                        continue
                    if c["ok"] is True and abs(e - g) > tol:
                        errs.append(f"receipt: recheck {c['name']} says ok but |{e} - {g}| > tol {tol}")
                except (TypeError, ValueError):
                    if c["ok"] is True and str(c["expected"]) != str(c["got"]):
                        errs.append(f"receipt: recheck {c['name']} says ok but expected != got")
            bad = [c.get("name") for c in checks if c.get("ok") is not True]
            if bad:
                errs.append(f"receipt: recheck failed for {bad}")
        except Exception as e:
            errs.append(f"receipt: recheck.json unreadable: {e}")
        if facts_path.exists() and rj.stat().st_mtime < facts_path.stat().st_mtime:
            errs.append("receipt: recheck.json is older than facts.json: rerun recheck.py after analysis.py")
    sc = wd / "selfcheck.md"
    ids = re.findall(r"^\*\*([A-D]\d+b?)\s", (HERE.parent / "references" / "pitfalls.md").read_text(encoding="utf-8"), re.M)
    if not sc.exists():
        errs.append("receipt: selfcheck.md missing")
    else:
        t = sc.read_text(encoding="utf-8")
        line_re = lambda i: re.compile(rf"^\W*{i}(?![0-9b])\W+(PASS|FIXED|N/?A)\b\W+(.{{8,}})$", re.M | re.I)
        missing = [i for i in ids if not line_re(i).search(t)]
        if missing:
            errs.append(f"receipt: selfcheck.md needs a line '<ID> PASS|FIXED|N/A — <evidence, 8+ chars>' "
                        f"for each pitfall; missing/incomplete: {missing}")
        if not re.search(rf"^run_id:\s*{re.escape(run_id)}\s*$", t, re.M):
            errs.append(f"receipt: selfcheck.md must contain the line 'run_id: {run_id}' (from facts.json): "
                        f"the self-check has to be redone for this analysis run")
        open_items = [l.strip() for l in t.splitlines() if re.search(r"\b(FAIL|TODO|PENDING)\b", l)]
        if open_items:
            errs.append(f"receipt: selfcheck.md has open items: {open_items[:5]}")
    return errs


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--template", default="report_template.md")
    ap.add_argument("--facts", default="facts.json")
    ap.add_argument("--claims", default="claims.json")
    ap.add_argument("--alignment", default="alignment.md")
    ap.add_argument("--out", default="deliver")
    ap.add_argument("--formats", default="md,html,docx,pdf")
    ap.add_argument("--title", default=None)
    ap.add_argument("--lint-only", action="store_true", help="check template/claims only; no gates on receipts")
    a = ap.parse_args()
    wd = Path(a.workdir).resolve()
    out = (wd / a.out)
    formats = [f.strip() for f in a.formats.split(",") if f.strip()]
    errors, report = [], {}

    # Gate 1: completed alignment record and required formats
    aerr, required = check_alignment(wd / a.alignment)
    errors += aerr
    if set(required) - set(formats):
        errors.append(f"formats: alignment requires {required}, --formats gives {formats}")

    template = (wd / a.template).read_text(encoding="utf-8")
    facts_doc = json.loads((wd / a.facts).read_text(encoding="utf-8"))
    facts, methods = facts_doc["facts"], facts_doc.get("methods", [])

    # Gate 2: verification receipts bound to this analysis run (skipped in --lint-only)
    if not facts_doc.get("run_id"):
        errors.append("facts.json has no run_id: write it with ida_helpers.FactStore")
    if not a.lint_only:
        errors += check_receipts(wd, wd / a.facts, facts_doc.get("run_id") or "<missing>")
    for k, f in facts.items():
        if f.get("kind") in ("rate", "value", "count"):
            v = f.get("value")
            if v is None or not math.isfinite(float(v)):
                errors.append(f"fact {k}: value is missing or not finite")
                continue
            nums = re.findall(r"-?[\d,]*\.?\d+(?:[eE][+-]?\d+)?", str(f.get("display", "")))
            if len(nums) != 1:
                errors.append(f"fact {k}: display {f.get('display')!r} must show exactly one number (its value); "
                              f"put sample sizes etc. in their own facts")
            else:
                shown = nums[0].replace(",", "")
                mant = re.split(r"[eE]", shown)[0]
                dec = len(mant.split(".")[1]) if "." in mant else 0
                scale = 10 ** int(re.split(r"[eE]", shown)[1]) if re.search(r"[eE]", shown) else 1
                if abs(float(shown) - float(v)) > 0.5 * 10 ** -dec * scale + 1e-9:
                    errors.append(f"fact {k}: display {f['display']!r} does not match value {v}")
        if f.get("link"):
            try:
                tp, ec, ent, col = f["link"]
                tt = pd.read_csv(wd / tp, dtype={ec: str}, keep_default_na=False)
                cell = tt.loc[tt[ec] == str(ent), col]
                if len(cell) != 1:
                    errors.append(f"fact {k}: link row {ent!r} not found exactly once in {tp}")
                else:
                    raw = re.sub(r"[^0-9.\-]", "", str(cell.iloc[0]))
                    dec = len(raw.split(".")[1]) if "." in raw else 0
                    tol = 0.5 * 10 ** -dec + 1e-9          # CSV is rounded: allow half a display unit
                    if abs(float(raw) - float(f["value"])) > tol:
                        errors.append(f"fact {k} = {f['value']} but {tp}[{ent}][{col}] = {cell.iloc[0]}")
            except Exception as e:
                errors.append(f"fact {k}: link check failed: {e}")
        if f.get("kind") == "rate" and not f.get("denominator_def"):
            errors.append(f"fact {k}: rate without denominator definition")
        if not f.get("definition"):
            errors.append(f"fact {k}: missing definition")

    # Gate 3: claims
    claims = {}
    cp = wd / a.claims
    if cp.exists():
        for c in json.loads(cp.read_text(encoding="utf-8")):
            try:
                ok, why = check_claim(c, wd, facts)
            except Exception as e:
                ok, why = False, f"{type(e).__name__}: {e}"
            c["_ok"], c["_why"] = ok, why
            claims[c["id"]] = c
    report["claims"] = {k: {"ok": v["_ok"], "why": v["_why"]} for k, v in claims.items()}

    # Gate 4: lint (template, claim sentences, method notes)
    lerr, lwarn = lint(template, facts)
    for cid, c in claims.items():
        for part in ("prefix", "suffix"):
            _, cwarn = lint(str(c.get(part, "")))
            lwarn += [f"claim {cid} {part}: {w}" for w in cwarn]
    for i, mnote in enumerate(methods, 1):
        merr, mwarn = lint(mnote)
        lerr += [f"method note {i}: {e}" for e in merr if "superlative" in e]
        lwarn += [f"method note {i}: {w}" for w in mwarn]
    errors += lerr
    report["warnings"] = lwarn

    used, rendered = set(), {"values": [], "cells": [], "grids": [], "tables": 0, "figs": [], "copied": {}}
    filled = fill(template, facts, methods, claims, wd, out / "assets", errors, used, rendered)
    filled = filled.replace("__DEFINITIONS__", definitions_table(facts, used))
    filled = re.sub(r"<!--.*?-->", "", filled, flags=re.S)   # no authoring comments in deliverables
    if len(set(rendered["figs"])) != len(rendered["figs"]):
        errors.append("the same figure path is inserted twice")

    report["errors"] = errors
    if errors or a.lint_only:
        (wd / "render_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n".join(["ERRORS:"] + errors if errors else ["lint ok"]))
        if lwarn:
            print("\n".join(["WARNINGS:"] + lwarn))
        sys.exit(1 if errors else 0)

    out.mkdir(parents=True, exist_ok=True)
    md = out / "report.md"
    md.write_text(filled, encoding="utf-8")
    title = a.title or next((l.lstrip("# ").strip() for l in filled.splitlines() if l.startswith("# ")), "Report")
    body_for_export = out / ".export.md"
    # pandoc gets the title from metadata; drop the H1 to avoid a duplicate title
    body_for_export.write_text(re.sub(r"\A\s*# .*\n", "", filled, count=1), encoding="utf-8")
    try:
        files = export(body_for_export, out, formats, title)
    except RenderError as e:
        print(f"EXPORT FAILED: {e}")
        sys.exit(2)
    finally:
        body_for_export.unlink(missing_ok=True)
    if "md" in formats:
        files["md"] = str(md)
    else:
        md.unlink()
    problems = verify_outputs(files, rendered)
    report.update({"files": files, "facts_used": sorted(used), "output_problems": problems})
    (wd / "render_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for k, v in files.items():
        print(f"{k}: {v}")
    if lwarn:
        print("\n".join(["WARNINGS (review each):"] + lwarn))
    if problems:
        print("\n".join(["OUTPUT PROBLEMS:"] + problems))
        sys.exit(3)
    print("render ok")


if __name__ == "__main__":
    main()
