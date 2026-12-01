#!/usr/bin/env python3
"""Profile every data file and surface the traps before any analysis.

Usage:
    python3 profile_data.py <file_or_dir> [more ...] --out <workdir>/00_profile

Writes profile.md (read this first) and profile.json. Raw files are never modified.
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ida_helpers import (CSV_ENCODINGS, _as_text, flag_scale_typos,  # noqa: E402
                         normalize_key, normalize_text, value_shapes)

DATA_SUFFIXES = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls", ".json", ".parquet"}
KEY_HINT = re.compile(r"(^id$|_id$|^id_|编号|号$|代码|code|key|账号|工号|学号|订单号|sku)", re.I)
DATE_HINT = re.compile(r"(date|time|日期|时间|年月|月份|期|day|month|year|更新|提交|created|updated)", re.I)


DOC_SUFFIXES = {".md", ".pdf", ".docx", ".doc", ".rtf"}
SKIP_DIRS = re.compile(r"^(analysis_\d{8}|__pycache__)$")  # this skill's workdirs only


def find_files(inputs, out: Path):
    """Data files + documentation files. Skips hidden folders, previous analysis workdirs
    (analysis_YYYYMMDD) and the output folder, so reruns never ingest generated files."""
    files, docs, skipped = [], [], []
    out = out.resolve()
    for p in map(Path, inputs):
        if not p.exists():
            sys.exit(f"input path does not exist: {p}")
        cand = sorted(p.rglob("*")) if p.is_dir() else [p]
        for f in cand:
            if not f.is_file():
                continue
            rel = f.relative_to(p) if p.is_dir() else Path(f.name)
            if any(part.startswith(".") or SKIP_DIRS.match(part) for part in rel.parts[:-1]) \
                    or f.resolve().is_relative_to(out):
                if f.suffix.lower() in DATA_SUFFIXES | DOC_SUFFIXES:
                    skipped.append(str(f))
                continue
            if f.suffix.lower() in DATA_SUFFIXES:
                files.append(f)
            elif f.suffix.lower() in DOC_SUFFIXES:
                docs.append(f)
    return files, docs, skipped


class DocumentFile(Exception):
    pass


def looks_tabular(path: Path) -> bool:
    """A .txt is a table only if most of its first lines split into the same number (>1) of fields."""
    raw = path.read_bytes()[:20000]
    for enc in CSV_ENCODINGS:
        try:
            lines = [l for l in raw.decode(enc).splitlines() if l.strip()][:20]
            break
        except UnicodeDecodeError:
            continue
    else:
        return False
    for sep in (",", "\t", "|", ";"):
        counts = [l.count(sep) for l in lines]
        if counts and counts[0] >= 1 and sum(c == counts[0] for c in counts) >= 0.8 * len(counts):
            return True
    return False


def load(path: Path):
    suf = path.suffix.lower()
    notes = []
    if suf == ".txt" and not looks_tabular(path):
        raise DocumentFile("looks like documentation, not a table: READ IT as context (data dictionary / readme)")
    if suf in (".csv", ".tsv", ".txt"):
        sep = "\t" if suf == ".tsv" else None
        for enc in CSV_ENCODINGS:
            try:
                df = pd.read_csv(path, encoding=enc, dtype=str, sep=sep, engine="python",
                                 keep_default_na=False, na_values=[""])
                notes.append(f"encoding={enc}")
                if enc not in ("utf-8", "utf-8-sig"):
                    notes.append("NOT UTF-8: always pass this encoding when reading")
                return {path.name: df}, notes
            except (UnicodeDecodeError, UnicodeError):
                continue
    if suf in (".xlsx", ".xlsm", ".xls"):
        sheets = pd.read_excel(path, sheet_name=None, dtype=str, keep_default_na=False, na_values=[""])
        notes.append(f"{len(sheets)} sheet(s): {list(sheets)}")
        return {f"{path.name}::{k}": v for k, v in sheets.items()}, notes
    if suf == ".json":
        return {path.name: _as_text(pd.read_json(path, dtype=False))}, notes
    if suf == ".parquet":
        return {path.name: _as_text(pd.read_parquet(path))}, notes
    return {}, [f"could not read {path}"]


def numeric_view(s: pd.Series):
    t = s.dropna().map(normalize_text).dropna()
    if t.empty:
        return t.astype(object), pd.Series(dtype=float)
    num = pd.to_numeric(t.str.replace(",", "", regex=False), errors="coerce")
    return t, num


def unit_tokens(t: pd.Series):
    """Non-numeric prefixes/suffixes attached to numbers, e.g. '元', 'k', '天', '%'."""
    m = t.str.extract(r"^([^\d\-+.]*)[\-+]?\d[\d,.]*\s*([^\d\s]*)$")
    toks = pd.concat([m[0], m[1]]).dropna()
    toks = toks[toks != ""]
    return toks.value_counts().head(10).to_dict()


def profile_column(name, s: pd.Series):
    n = len(s)
    raw_nonnull = s.dropna()
    t, num = numeric_view(s)
    info = {
        "column": name,
        "missing": int(n - len(t)),
        "missing_pct": round(100 * (n - len(t)) / n, 1) if n else 0,
        "unique": int(t.nunique()),
        "numeric_share": round(float(num.notna().mean()), 3) if len(t) else 0,
        "shapes": value_shapes(raw_nonnull, 6).to_dict(),
        "flags": [],
    }
    if len(t) == 0:
        info["flags"].append("EMPTY column")
        return info
    # whitespace / full-width residue
    ws = int((raw_nonnull.astype(str) != raw_nonnull.astype(str).str.strip()).sum())
    fw = int(raw_nonnull.astype(str).str.contains(r"[！-～　]").sum())
    if ws:
        info["flags"].append(f"{ws} values with leading/trailing whitespace")
    if fw:
        info["flags"].append(f"{fw} values with full-width characters")
    pure_num = all(re.fullmatch(r"9\+?(\.9\+?)?", k) for k in info["shapes"])  # ints mixed with decimals is fine
    if len(info["shapes"]) > 1 and info["unique"] > 20 and not pure_num:
        info["flags"].append("MIXED FORMATS (several value shapes): inspect before parsing")
    # mostly numeric but with tokens
    numberish = t.str.fullmatch(r"[^\d]{0,3}[\-+]?\d[\d,.]*\s*[^\d\s]{0,4}").mean()
    toks = unit_tokens(t) if numberish >= 0.5 else {}
    if len(toks) > 5 or KEY_HINT.search(name):  # codes/IDs with letters are not units (see KEY flags)
        toks = {}
    if 0.2 < info["numeric_share"] < 1 or toks:
        nonnum = t[num.isna()]
        if len(nonnum):
            info["non_numeric_examples"] = nonnum.value_counts().head(8).to_dict()
        if toks:
            info["unit_tokens"] = toks
            info["flags"].append(f"numbers carry unit/format tokens {list(toks)}: parse with explicit unit factors")
    # numeric stats + scale typos
    if num.notna().sum() >= 20:
        v = num.dropna()
        info["numeric"] = {k: round(float(x), 3) for k, x in v.describe(percentiles=[.01, .25, .5, .75, .99]).items()}
        typos = flag_scale_typos(v)
        if len(typos):
            k = int(typos["suspected_factor"].notna().sum())
            if len(typos) <= 0.05 * len(v):
                info["flags"].append(f"{len(typos)} extreme values; {k} would be normal if off by x10/x100/x1000 (likely typos or unit errors)")
            else:
                info["flags"].append(f"{len(typos)} values ({100*len(typos)/len(v):.0f}%) far from the bulk: probably a different SUBGROUP or UNIT; compare by group before treating as typos")
            info["extreme_examples"] = typos.head(10).reset_index(drop=True).to_dict(orient="records")
        serial = v[(v >= 20000) & (v <= 60000) & (v == v.round())]
        if DATE_HINT.search(name) and len(serial):
            info["flags"].append(f"{len(serial)} values look like Excel serial dates")
    # categorical view + near-duplicate labels
    if info["unique"] <= 60:
        vc = t.value_counts()
        info["values"] = vc.head(60).to_dict()
        near = near_duplicate_labels(list(vc.index))
        if near:
            info["near_duplicate_labels"] = near
            info["flags"].append("label variants that may be the SAME category: build a mapping")
    else:
        info["top_values"] = t.value_counts().head(5).to_dict()
    if KEY_HINT.search(name) or (info["unique"] > 0.5 * len(t) and info["unique"] > 50):
        info["key_candidate"] = True
        norm = t.map(normalize_key)
        if norm.nunique() != t.nunique():
            info["flags"].append(f"KEY: {t.nunique()} raw distinct -> {norm.nunique()} after normalisation (format variants of the same id)")
        dup = int(norm.duplicated().sum())
        if dup:
            info["flags"].append(f"KEY: {dup} repeated values: one entity has several rows (events / snapshots / duplicates)")
    if DATE_HINT.search(name):
        info["date_candidate"] = True
        if info["unique"] <= 12:
            info["flags"].append("few distinct values: a period or SNAPSHOT column? (snapshot only if the same "
                                 "entity appears once per value)")
    return info


def near_duplicate_labels(labels):
    """Pairs that are equal after normalisation, or where one contains the other."""
    out = []
    norm = {l: re.sub(r"[\s\W_]+", "", str(normalize_text(l))).lower() for l in labels}
    for a, b in itertools.combinations(labels, 2):
        na, nb = norm[a], norm[b]
        if not na or not nb:
            continue
        if na == nb or (min(len(na), len(nb)) >= 2 and (na in nb or nb in na)):
            out.append([a, b])
    return out[:30]


ALT_NORMALIZERS = {
    "strip leading letters": lambda x: re.sub(r"^[A-Za-z]+(?=\d)", "", x),
    "strip leading zeros": lambda x: x.lstrip("0"),
    "digits only": lambda x: re.sub(r"\D", "", x),
    "drop -suffix / _suffix": lambda x: re.split(r"[-_/]", x)[0],
}


def cross_table_keys(tables, profiles):
    """Overlap of normalised key columns across tables (raw vs normalised)."""
    cands = [(t, c["column"]) for t, p in profiles.items() for c in p["columns"] if c.get("key_candidate")
             and (KEY_HINT.search(c["column"]) or not all(set(k) <= set("汉+ ") for k in c["shapes"]))]  # skip names
    res = []
    for (t1, c1), (t2, c2) in itertools.combinations(cands, 2):
        if t1 == t2:
            continue
        a, b = tables[t1][c1].dropna().astype(str), tables[t2][c2].dropna().astype(str)
        na = {x for x in a.map(normalize_key) if isinstance(x, str)}
        nb = {x for x in b.map(normalize_key) if isinstance(x, str)}
        if not na or not nb:
            continue
        inter = len(na & nb)
        hints, collisions = {}, {}
        for label, fn in ALT_NORMALIZERS.items():
            ta = {}
            for x in na:
                ta.setdefault(fn(x), set()).add(x)
            tb = {}
            for x in nb:
                tb.setdefault(fn(x), set()).add(x)
            ta.pop("", None), tb.pop("", None)
            joint = len(set(ta) & set(tb))
            if joint > inter:
                hints[label] = joint - inter
                col = sum(1 for v in list(ta.values()) + list(tb.values()) if len(v) > 1)
                if col:
                    collisions[label] = col
        best = inter + max(hints.values(), default=0)
        if best < 0.2 * min(len(na), len(nb)):
            continue
        raw_inter = len(set(a) & set(b))
        rows_left_unmatched_raw = int((~a.isin(set(b))).sum())
        res.append({
            "extra_matches_if": hints, "transform_collisions": collisions,
            "left": f"{t1}[{c1}]", "right": f"{t2}[{c2}]",
            "left_unique_norm": len(na), "right_unique_norm": len(nb),
            "overlap_raw": raw_inter, "overlap_normalized": inter,
            "left_rows_unmatched_raw": rows_left_unmatched_raw,
            "left_not_in_right": len(na - nb), "right_not_in_left": len(nb - na),
            "sample_left_only": sorted(na - nb)[:5], "sample_right_only": sorted(nb - na)[:5],
        })
    return res


def write_md(profiles, joins, out: Path, docs=(), failed=(), skipped=()):
    L = ["# Data profile", "",
         "Read every FLAG. Each one becomes a line in the cleaning decision table (data_card.md).",
         "For keys, trust the unique-value counts and the 'would match after' hints, not raw overlap alone:",
         "one entity spelled several ways still overlaps on its clean spelling.", ""]
    if failed:
        L += ["## FILES THAT COULD NOT BE READ (resolve before analysis; tell the user)", ""] + [f"- {x}" for x in failed] + [""]
    if skipped:
        L += ["## Skipped (hidden folders, earlier analysis_YYYYMMDD workdirs, this profile's output)", "",
              "If any of these is real source data, pass it explicitly.", ""] + [f"- {x}" for x in skipped] + [""]
    if docs:
        L += ["## Documentation files (read them before the data card)", ""] + [f"- {d}" for d in docs] + [""]
    for tname, p in profiles.items():
        L += [f"## {tname}", "", f"- rows: {p['rows']}, columns: {p['n_columns']}",
              f"- exact duplicate rows: {p['exact_duplicate_rows']}"]
        L += [f"- note: {n}" for n in p["notes"]]
        L += ["", "| column | missing% | unique | numeric share | shapes | flags |", "|---|---|---|---|---|---|"]
        for c in p["columns"]:
            shapes = "; ".join(f"`{k}`×{v}" for k, v in list(c["shapes"].items())[:4])
            flags = "<br>".join(c["flags"]) or ""
            L.append(f"| {c['column']} | {c['missing_pct']} | {c['unique']} | {c['numeric_share']} | {shapes} | {flags} |")
        L.append("")
        for c in p["columns"]:
            extra = {k: c[k] for k in ("values", "top_values", "near_duplicate_labels", "unit_tokens",
                                       "non_numeric_examples", "extreme_examples", "numeric") if k in c}
            if extra:
                L += [f"### {tname} · {c['column']}", "", "```json",
                      json.dumps(extra, ensure_ascii=False, default=str)[:3000], "```", ""]
    L += ["## Cross-table key overlap", ""]
    if not joins:
        L.append("No key pairs with substantial overlap were detected. Check join keys manually.")
    for j in joins:
        warn = " **<- normalisation changes the match: use normalize_key**" if j["overlap_raw"] != j["overlap_normalized"] else ""
        L.append(f"- {j['left']} ↔ {j['right']}: raw overlap {j['overlap_raw']}, normalised {j['overlap_normalized']}; "
                 f"left ROWS unmatched without normalisation {j['left_rows_unmatched_raw']}; "
                 f"left-only {j['left_not_in_right']} (e.g. {j['sample_left_only']}), right-only {j['right_not_in_left']} "
                 f"(e.g. {j['sample_right_only']}){warn}")
        if j["extra_matches_if"]:
            L.append(f"  - **unmatched keys would match after: {j['extra_matches_if']}** -> check the pattern and add it to the key normaliser")
        if j.get("transform_collisions"):
            L.append(f"  - transforms that merge DIFFERENT raw ids into one: {j['transform_collisions']} -> do not use those blindly")
    out.write_text("\n".join(L) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    files, docfiles, skipped = find_files(a.inputs, out)
    if not files:
        sys.exit("no data files found")
    import os
    base = Path(os.path.commonpath([f.resolve().parent for f in files + docfiles]))
    relname = lambda f: str(f.resolve().relative_to(base))
    tables, profiles = {}, {}
    docs = [relname(d) for d in docfiles]
    failed = []
    for f in files:
        try:
            loaded, notes = load(f)
        except DocumentFile as e:
            docs.append(relname(f))
            print(f"DOC  {f}: {e}")
            continue
        except Exception as e:  # unreadable or non-tabular file: report, do not crash
            failed.append(f"{relname(f)}: {type(e).__name__}: {e}")
            print(f"FAILED {f}: {type(e).__name__}: {e}")
            continue
        loaded = {k.replace(f.name, relname(f), 1): v for k, v in loaded.items()}  # unique names
        for tname, df in loaded.items():
            df.columns = [str(c) for c in df.columns]
            tables[tname] = df
            profiles[tname] = {
                "file": str(f), "rows": len(df), "n_columns": df.shape[1], "notes": notes,
                "exact_duplicate_rows": int(df.duplicated().sum()),
                "columns": [profile_column(c, df[c]) for c in df.columns],
            }
    joins = cross_table_keys(tables, profiles)
    (out / "profile.json").write_text(json.dumps({"tables": profiles, "joins": joins, "documents": docs,
                                                  "failed": failed, "skipped": skipped}, ensure_ascii=False,
                                                 indent=1, default=str), encoding="utf-8")
    write_md(profiles, joins, out / "profile.md", docs, failed, skipped)
    nflags = sum(len(c["flags"]) for p in profiles.values() for c in p["columns"])
    print(f"profiled {len(tables)} table(s) from {len(files)} file(s); {nflags} flags; see {out/'profile.md'}")


if __name__ == "__main__":
    main()
