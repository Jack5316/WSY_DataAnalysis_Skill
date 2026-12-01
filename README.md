# WSY Data Analysis Skill

Insight Data Analyst（数据分析助手），版本 1.1.0。把整理得不好的表格交给它：先摸清数据、提出值得问的问题，再在核对通过后给出 Markdown、PDF、Word 和 HTML 报告。

An agent skill for CSV, Excel, JSON, and Parquet. It profiles messy tables, proposes insight questions, settles clear issues from evidence, asks before ambiguous choices, and exports a checked report. Every number in the report comes from `facts.json`. Every superlative is checked in `claims.json`. The renderer refuses to export when a gate fails.

## Install

Copy `insight-data-analyst/` into the agent's skills directory so `SKILL.md` is discovered:

```bash
cp -R insight-data-analyst ~/.agents/skills/insight-data-analyst
```

## What you get

| Piece | Role |
|---|---|
| `scripts/profile_data.py` | Profile every file, flag traps, check cross-table key overlap |
| `scripts/ida_helpers.py` | Loading, key normalisation, joins, units, outliers, `FactStore` |
| `scripts/render_report.py` | Lint, fill the template, export md / html / docx / pdf |
| `references/` | Pitfalls, analysis recipes, question design, report writing |
| `templates/` | Data card, alignment record, report, claims example |

Guards cover join-key mismatch, snapshot double counting, label variants, mixed units, typo outliers, shifting denominators, unverified superlatives, collinearity, misused effect sizes, and weighting mistakes.

## Requirements

```bash
pip install pandas numpy openpyxl pyarrow matplotlib statsmodels python-docx playwright
playwright install chromium
```

Word and PDF also need [pandoc](https://pandoc.org/). Chrome can stand in for Chromium when rendering PDF.

## Start an analysis

```bash
python3 insight-data-analyst/scripts/profile_data.py <files-or-folder> --out <workdir>/00_profile
```

Raw files are never modified. The agent then follows [`insight-data-analyst/SKILL.md`](insight-data-analyst/SKILL.md): data card, questions, alignment, cleaning, analysis, recheck, and render.

## When to use it

Use it when the request is to analyse files without a precise question, including 数据分析助手、帮我分析这些数据、看看这些数据能发现什么、提出洞察问题、数据洞察报告.

Leave it unused for classroom ML notebooks, model building as the main goal, auditing an existing report, or a single chart.
