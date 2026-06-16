# arXiv hep-th Corpus — Data Card

This document describes the contents of `corpus.db`, a SQLite database of 3,000
arXiv papers in the high-energy theory (`hep-th`) and related physics categories.
It is intended to bring any agent or collaborator up to speed on the data without
requiring access to the collection code.

---

## At a glance

| Property | Value |
|----------|-------|
| Format | SQLite 3 |
| File | `corpus.db` |
| Papers | 3,000 |
| Papers with extracted sections | 2,952 (98.4 %) |
| Total sections | 48,854 |
| Total section text | ~262 million characters |
| Publication date range | 2007-11-29 → 2026-05-28 |
| Primary category | hep-th (60 %), gr-qc (14 %), hep-ph (8 %), others |
| Collected | 2026-05-31 |

---

## Sampling strategy

Papers were collected from the arXiv API with **six evenly-sized date windows**
to ensure temporal diversity:

| Window | Papers | Era |
|--------|--------|-----|
| 2007 (pre-2008) | 500 | Old-style IDs (`hep-th/07xxxxx`), LaTeX fallback |
| 2012 | 500 | ar5iv era, moderate coverage |
| 2016 | 499 | ar5iv era, good coverage |
| 2020 | 499 | ar5iv era, high coverage |
| 2023 | 499 | Transition to native HTML |
| 2026 | 500 | Native arXiv HTML era |

All papers were queried with `cat:hep-th` — the primary category may be a related
field (gr-qc, hep-ph, etc.) because arXiv cross-lists papers.

---

## Schema

```sql
CREATE TABLE papers (
    -- Identity
    arxiv_id         TEXT PRIMARY KEY,  -- "2301.12345v1" or "hep-th/9711200v3"
    identifier       TEXT NOT NULL,     -- normalised, no version: "2301.12345"
    version          INTEGER,           -- NULL if no version was in the queried ID
    is_old_style     INTEGER NOT NULL,  -- 1 for archive/YYMMNNN format, 0 otherwise

    -- Bibliographic metadata
    title            TEXT,
    abstract         TEXT,
    authors          TEXT,              -- JSON array of name strings
    categories       TEXT,              -- JSON array of all category tags
    primary_category TEXT,
    published        TEXT,              -- ISO-8601, first submission date
    updated          TEXT,              -- ISO-8601, most recent revision
    doi              TEXT,              -- NULL if not assigned
    journal_ref      TEXT,              -- NULL if not published in a journal
    comment          TEXT,              -- author's submission comment

    -- Section extraction
    section_backend  TEXT,             -- 'native_html' | 'ar5iv' | 'latex' | NULL
    section_partial  INTEGER,          -- 1 if extraction was known-incomplete
    sections         TEXT,             -- JSON array of Section objects (see below)
    extraction_notes TEXT,             -- JSON array of human-readable caveats

    -- Fetch provenance
    fetch_status     TEXT NOT NULL,    -- 'ok' | 'no_sections' | 'error'
    error_msg        TEXT,             -- populated when fetch_status = 'error'
    fetched_at       TEXT NOT NULL     -- ISO-8601 UTC timestamp of collection
);
```

---

## Section JSON structure

`sections` is a JSON array of nested objects.  Each object represents one
`\section`, `\subsection`, or `\subsubsection` (level 1/2/3 respectively).

```json
[
  {
    "title":     "Introduction",
    "canonical": "introduction",
    "level":     1,
    "number":    "1",
    "text":      "In this paper we study... (full body text, ~5 k chars avg)",
    "label":     "sec:intro",
    "children":  [
      {
        "title":     "Motivation",
        "canonical": "introduction",
        "level":     2,
        "number":    "1.1",
        "text":      "...",
        "label":     null,
        "children":  []
      }
    ]
  },
  { "title": "The Model", "canonical": "methods", "level": 1, ... },
  ...
]
```

**Field notes:**

| Field | Notes |
|-------|-------|
| `title` | Printed heading exactly as it appears in the paper |
| `canonical` | Normalised category key (see table below); `null` if unrecognised |
| `level` | 1 = `\section`, 2 = `\subsection`, 3 = `\subsubsection` |
| `number` | Section number string ("2.1") if recoverable; `null` otherwise |
| `text` | Body text rendered to plain unicode; math preserved as `$...$` |
| `label` | LaTeX `\label` value or HTML `id` attribute; `null` if absent |
| `children` | Nested subsections (same structure, recursively) |

**Level breakdown across all 48,854 sections:**

| Level | Count | Share |
|-------|-------|-------|
| h1 (section) | 23,441 | 48 % |
| h2 (subsection) | 18,467 | 38 % |
| h3 (subsubsection) | 6,946 | 14 % |

**Top canonical keys** (sections whose title matched a known alias):

| Key | Count | Typical headings |
|-----|-------|-----------------|
| `related_work` | 6,826 | "Related Work", "Background", "Prior Work" |
| `introduction` | 5,984 | "Introduction", "Motivation", "Overview" |
| `references` | 2,891 | "References", "Bibliography" |
| `appendix` | 2,512 | "Appendix", "Supplementary Material" |
| `methods` | 2,030 | "Methods", "Setup", "The Model", "Formalism" |
| `conclusion` | 1,800 | "Conclusions", "Summary", "Outlook" |
| `discussion` | 1,547 | "Discussion", "Discussion and Conclusions" |
| `acknowledgements` | 1,446 | "Acknowledgements", "Acknowledgments" |
| `results` | 821 | "Results", "Numerical Results" |

---

## Extraction backends

Three routes were used; the best available was chosen per paper:

| Backend | Count | Description |
|---------|-------|-------------|
| `ar5iv` | 2,066 | HTML from `ar5iv.org` (LaTeXML rendering). v1 only; may differ from latest version. Covers most pre-2024 papers. |
| `native_html` | 769 | HTML from `arxiv.org/html/` (official LaTeXML). Available for papers submitted after 2023-12-01 where conversion succeeded. |
| `latex` | 117 | Source tarball downloaded and parsed with TexSoup + pylatexenc. Fallback when both HTML routes fail. |
| `none` / NULL | 48 | No sections extracted (metadata-only rows). |

**`section_partial = 1`** is set on 1,262 papers where the extraction was
known-incomplete — for example, ar5iv reported a partial LaTeXML conversion, or
the TexSoup fallback could not parse all environments. The `extraction_notes` field
explains why.

---

## Metadata statistics

| Field | Statistic |
|-------|-----------|
| Average abstract length | 900 chars (range 68–2,798) |
| Average authors per paper | 2.5 |
| Papers with DOI | varies (journal-published subset) |

**Category distribution** (primary_category):

| Category | Papers | Notes |
|----------|--------|-------|
| hep-th | 1,802 | High-energy physics — theory |
| gr-qc | 420 | General relativity & quantum cosmology |
| hep-ph | 247 | High-energy physics — phenomenology |
| math-ph | 84 | Mathematical physics |
| quant-ph | 83 | Quantum physics |
| astro-ph.CO | 74 | Cosmology |
| cond-mat.str-el | 47 | Strongly correlated electrons |
| others | 243 | ~20 additional categories |

---

## Fetch status

| Status | Count | Meaning |
|--------|-------|---------|
| `ok` | 2,952 | Metadata + sections successfully extracted |
| `no_sections` | 45 | Metadata only; all extractors returned nothing (e.g. PDF-only paper, very old format) |
| `error` | 3 | Fetch failed entirely (likely transient network error at collection time) |

---

## Working with the database

### Python (pandas)

```python
import json, sqlite3
import pandas as pd

conn = sqlite3.connect("corpus.db")

# Load all papers
df = pd.read_sql_query("SELECT * FROM papers", conn, parse_dates=["published"])
df["year"]         = df["published"].dt.year
df["backend"]      = df["section_backend"].fillna("none")
df["num_sections"] = df["sections"].apply(
    lambda s: len(json.loads(s)) if pd.notna(s) and s else 0
)

# Filter to papers with sections
with_sections = df[df["num_sections"] > 0]
```

### Flatten sections into one row per section

```python
records = []
for _, row in df[df["num_sections"] > 0].iterrows():
    for s in json.loads(row["sections"]):
        records.append({
            "arxiv_id": row["arxiv_id"],
            "backend":  row["backend"],
            "year":     row["year"],
            "title":    s["title"],
            "canonical": s.get("canonical") or "",
            "level":    s["level"],
            "text":     s["text"],
            "text_len": len(s["text"]),
        })
secs = pd.DataFrame(records)
# 48,854 rows
```

### Useful SQL queries

```sql
-- Papers sorted by section count
SELECT arxiv_id, title, JSON_ARRAY_LENGTH(sections) AS n
FROM papers
WHERE sections IS NOT NULL
ORDER BY n DESC
LIMIT 10;

-- All introduction sections
SELECT p.arxiv_id, p.title, s.value->>'$.text' AS intro_text
FROM papers p,
     JSON_EACH(p.sections) s
WHERE s.value->>'$.canonical' = 'introduction';

-- Backend quality: average sections per paper
SELECT section_backend, COUNT(*) AS papers,
       AVG(JSON_ARRAY_LENGTH(sections)) AS avg_sections
FROM papers
WHERE sections IS NOT NULL
GROUP BY section_backend;

-- Papers from a specific year with sections
SELECT arxiv_id, title, section_backend
FROM papers
WHERE SUBSTR(published, 1, 4) = '2012'
  AND fetch_status = 'ok'
LIMIT 20;

-- Search by title keyword
SELECT arxiv_id, title, published
FROM papers
WHERE LOWER(title) LIKE '%black hole%'
ORDER BY published DESC;
```

### Retrieve and display one paper

```python
import json, sqlite3

conn = sqlite3.connect("corpus.db")

row = conn.execute(
    "SELECT * FROM papers WHERE arxiv_id = ?", ("hep-th/9711200v3",)
).fetchone()

# sections is a JSON string — parse it
sections = json.loads(row["sections"])
for s in sections:
    indent = "  " * (s["level"] - 1)
    print(f"{indent}[{s['level']}] {s['title']}  ({s['canonical'] or '—'})")
```

---

## Known limitations

- **ar5iv serves v1 only.** For papers with multiple versions, the extracted
  sections reflect v1 even when a later version was requested. The
  `section_partial` flag and `extraction_notes` field document these cases.

- **Section text is plain unicode.** Math is preserved as `$...$` where it
  appeared in the LaTeX source, but HTML-derived backends (ar5iv, native_html)
  strip MathML and may render equations inconsistently.

- **Partial LaTeXML conversions.** 1,262 papers have `section_partial = 1`.
  Their section text may be truncated or contain conversion artefacts. The
  `extraction_notes` JSON array explains what went wrong.

- **TexSoup limitations.** For the 117 papers served via the `latex` backend,
  very complex LaTeX (nested custom environments, heavy macro use) fell back to
  regex-based extraction, which is less structured. These cases are noted in
  `extraction_notes`.

- **3 error rows.** These papers have `fetch_status = 'error'` and `NULL`
  sections/metadata. They can be filtered out with `WHERE fetch_status != 'error'`.

- **Category bias.** The sampling query was `cat:hep-th`. Cross-listed papers
  appear with their *primary* category (gr-qc, hep-ph, etc.), so the corpus is
  not pure hep-th — it is an honest sample of what researchers in that community
  submit and cross-list.
