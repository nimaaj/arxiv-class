"""
arxiv_paper corpus explorer — interactive Streamlit dashboard.

Launch:
    uv run streamlit run scripts/explore.py
    uv run streamlit run scripts/explore.py -- --db /path/to/other.db

The dashboard loads the full corpus into memory once (cached), then applies
sidebar filters to every tab in real time.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# ── CLI: allow --db flag before streamlit swallows argv ──────────────────────
_parser = argparse.ArgumentParser(add_help=False)
_parser.add_argument("--db", default="corpus.db")
_args, _ = _parser.parse_known_args()
DB_PATH = Path(_args.db)

# ── Page config ──────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="arXiv Corpus Explorer",
    page_icon="📄",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Colour palette (one consistent colour per backend) ───────────────────────
BACKEND_COLOURS = {
    "native_html": "#4C72B0",
    "ar5iv":       "#DD8452",
    "latex":       "#55A868",
    "none":        "#C44E52",
}


# ── Data loading (cached for the session) ────────────────────────────────────

@st.cache_data(show_spinner="Loading corpus…")
def load_data(db_path: str) -> pd.DataFrame:
    """Read the papers table and pre-compute derived columns."""
    conn = sqlite3.connect(db_path)
    df = pd.read_sql_query(
        "SELECT * FROM papers",
        conn,
        parse_dates=["published", "updated", "fetched_at"],
    )
    conn.close()

    df["year"] = pd.to_datetime(df["published"], errors="coerce").dt.year.astype("Int64")
    df["backend"] = df["section_backend"].fillna("none")
    df["num_sections"] = df["sections"].apply(
        lambda s: len(json.loads(s)) if pd.notna(s) and s else 0
    )
    df["abstract_len"] = df["abstract"].str.len().fillna(0).astype(int)
    df["partial"] = df["section_partial"].astype(bool)
    df["authors_list"] = df["authors"].apply(
        lambda a: json.loads(a) if pd.notna(a) else []
    )
    df["num_authors"] = df["authors_list"].apply(len)
    return df


@st.cache_data(show_spinner="Expanding sections…")
def load_all_sections(db_path: str) -> pd.DataFrame:
    """Flatten every section from every paper into one DataFrame row per section."""
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT arxiv_id, section_backend, sections FROM papers WHERE sections IS NOT NULL"
    ).fetchall()
    conn.close()

    records = []
    for arxiv_id, backend, secs_json in rows:
        try:
            secs = json.loads(secs_json)
        except Exception:
            continue
        for s in secs:
            records.append({
                "arxiv_id": arxiv_id,
                "backend": backend or "none",
                "title": s.get("title", ""),
                "canonical": s.get("canonical") or "",
                "level": s.get("level", 1),
                "text_len": len(s.get("text", "")),
            })
    return pd.DataFrame(records)


# ── Sidebar filters ───────────────────────────────────────────────────────────

def render_sidebar(df: pd.DataFrame) -> pd.DataFrame:
    st.sidebar.header("Filters")

    # Database info
    st.sidebar.caption(f"Database: `{DB_PATH.name}`")
    st.sidebar.caption(f"{len(df):,} papers total")
    st.sidebar.divider()

    # Year range
    year_min = int(df["year"].min())
    year_max = int(df["year"].max())
    year_range = st.sidebar.slider(
        "Publication year", year_min, year_max, (year_min, year_max)
    )

    # Backend
    all_backends = sorted(df["backend"].unique())
    sel_backends = st.sidebar.multiselect("Backend", all_backends, default=all_backends)

    # Category — show top categories individually, lump rest as "other"
    top_cats = df["primary_category"].value_counts().head(10).index.tolist()
    all_cats_raw = sorted(df["primary_category"].dropna().unique())
    named = [c for c in all_cats_raw if c in top_cats]
    has_other = len(all_cats_raw) > len(named)
    cat_options = named + (["other"] if has_other else [])
    sel_cats = st.sidebar.multiselect("Category", cat_options, default=cat_options)

    # Status
    all_statuses = sorted(df["fetch_status"].unique())
    sel_statuses = st.sidebar.multiselect("Fetch status", all_statuses, default=all_statuses)

    # Apply filters
    mask = (
        df["year"].between(year_range[0], year_range[1])
        & df["backend"].isin(sel_backends)
        & df["fetch_status"].isin(sel_statuses)
    )
    if "other" in sel_cats:
        cat_mask = df["primary_category"].isin([c for c in sel_cats if c != "other"]) | (
            ~df["primary_category"].isin(top_cats)
        )
    else:
        cat_mask = df["primary_category"].isin(sel_cats)
    mask &= cat_mask

    filtered = df[mask].copy()
    st.sidebar.divider()
    st.sidebar.metric("Matched papers", f"{len(filtered):,}")
    return filtered


# ── Tab 1: Overview ───────────────────────────────────────────────────────────

def tab_overview(df: pd.DataFrame) -> None:
    # Key metric cards
    c1, c2, c3, c4 = st.columns(4)
    with_secs = df[df["num_sections"] > 0]
    c1.metric("Total papers", f"{len(df):,}")
    c2.metric("With sections", f"{len(with_secs):,}")
    c3.metric("Avg sections/paper", f"{with_secs['num_sections'].mean():.1f}" if len(with_secs) else "—")
    c4.metric("Backends exercised", str(df[df["backend"] != "none"]["backend"].nunique()))

    st.divider()

    # Papers per year coloured by backend
    col_left, col_right = st.columns(2)
    with col_left:
        st.subheader("Papers per year")
        year_backend = (
            df.groupby(["year", "backend"]).size().reset_index(name="count")
        )
        fig = px.bar(
            year_backend, x="year", y="count", color="backend",
            color_discrete_map=BACKEND_COLOURS,
            labels={"year": "Year", "count": "Papers", "backend": "Backend"},
        )
        fig.update_layout(margin=dict(t=10, b=10), height=320)
        st.plotly_chart(fig, use_container_width=True)

    with col_right:
        st.subheader("Backend distribution")
        backend_counts = df["backend"].value_counts().reset_index()
        backend_counts.columns = ["backend", "count"]
        fig = px.pie(
            backend_counts, names="backend", values="count",
            color="backend", color_discrete_map=BACKEND_COLOURS,
            hole=0.4,
        )
        fig.update_layout(margin=dict(t=10, b=10), height=320)
        st.plotly_chart(fig, use_container_width=True)

    st.divider()

    col_left, col_right = st.columns(2)
    with col_left:
        st.subheader("Top categories")
        cat_counts = (
            df["primary_category"].value_counts().head(12).reset_index()
        )
        cat_counts.columns = ["category", "count"]
        fig = px.bar(
            cat_counts, x="count", y="category", orientation="h",
            labels={"count": "Papers", "category": ""},
        )
        fig.update_layout(yaxis={"categoryorder": "total ascending"}, margin=dict(t=10, b=10), height=340)
        st.plotly_chart(fig, use_container_width=True)

    with col_right:
        st.subheader("Sections per paper")
        fig = px.histogram(
            with_secs, x="num_sections", nbins=40,
            labels={"num_sections": "Sections"},
            color_discrete_sequence=["#4C72B0"],
        )
        fig.update_layout(margin=dict(t=10, b=10), height=340)
        st.plotly_chart(fig, use_container_width=True)

    st.divider()

    col_left, col_right = st.columns(2)
    with col_left:
        st.subheader("Abstract length (chars)")
        fig = px.histogram(
            df[df["abstract_len"] > 0], x="abstract_len", nbins=40,
            labels={"abstract_len": "Characters"},
            color_discrete_sequence=["#DD8452"],
        )
        fig.update_layout(margin=dict(t=10, b=10), height=300)
        st.plotly_chart(fig, use_container_width=True)

    with col_right:
        st.subheader("Authors per paper")
        fig = px.histogram(
            df, x="num_authors", nbins=30,
            labels={"num_authors": "Authors"},
            color_discrete_sequence=["#55A868"],
        )
        fig.update_layout(margin=dict(t=10, b=10), height=300)
        st.plotly_chart(fig, use_container_width=True)


# ── Tab 2: Browse Papers ──────────────────────────────────────────────────────

def tab_browse(df: pd.DataFrame) -> None:
    search = st.text_input("Search title or arXiv ID", placeholder="e.g. black hole, 2301.12345")

    browse = df.copy()
    if search.strip():
        q = search.strip().lower()
        browse = browse[
            browse["title"].str.lower().str.contains(q, na=False)
            | browse["arxiv_id"].str.lower().str.contains(q, na=False)
        ]

    # Display table
    display_cols = ["arxiv_id", "title", "year", "primary_category", "backend", "num_sections", "partial", "fetch_status"]
    table = browse[display_cols].rename(columns={
        "arxiv_id": "ID",
        "primary_category": "category",
        "num_sections": "#sections",
    }).reset_index(drop=True)

    st.caption(f"{len(table):,} papers shown")

    selection = st.dataframe(
        table,
        use_container_width=True,
        hide_index=True,
        height=360,
        on_select="rerun",
        selection_mode="single-row",
    )

    # Paper detail panel
    if selection and selection.selection.rows:
        idx = selection.selection.rows[0]
        row = browse.iloc[idx]
        st.divider()
        st.subheader(f"📄 {row['title']}")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("arXiv ID", row["arxiv_id"])
        m2.metric("Year", str(int(row["year"])) if pd.notna(row["year"]) else "—")
        m3.metric("Backend", row["backend"])
        m4.metric("Sections", str(row["num_sections"]))

        with st.expander("Abstract", expanded=True):
            st.write(row["abstract"] or "—")

        if row["num_sections"] > 0 and pd.notna(row["sections"]):
            with st.expander(f"Section tree ({row['num_sections']} sections)", expanded=True):
                _render_sections(json.loads(row["sections"]))

        authors = row["authors_list"]
        if authors:
            with st.expander(f"Authors ({len(authors)})"):
                st.write(", ".join(authors))

        # Link to arXiv
        st.markdown(f"[Open on arXiv →](https://arxiv.org/abs/{row['arxiv_id']})")


def _render_sections(sections: list[dict], depth: int = 0) -> None:
    """Recursively render sections as an indented tree."""
    indent = "&nbsp;" * (depth * 6)
    for s in sections:
        canonical = f" `{s['canonical']}`" if s.get("canonical") else ""
        level_badge = f":gray[h{s.get('level', 1)}]"
        preview = (s.get("text") or "")[:280].replace("\n", " ")
        if len(s.get("text") or "") > 280:
            preview += "…"
        st.markdown(
            f"{indent}{level_badge} **{s.get('title', '?')}**{canonical}  \n"
            f"{indent}<small>{preview}</small>",
            unsafe_allow_html=True,
        )
        if s.get("children"):
            _render_sections(s["children"], depth + 1)


# ── Tab 3: Section Analysis ───────────────────────────────────────────────────

def tab_sections(df: pd.DataFrame, secs_df: pd.DataFrame) -> None:
    # Filter sections to match the current paper filter
    filtered_ids = set(df["arxiv_id"])
    secs = secs_df[secs_df["arxiv_id"].isin(filtered_ids)].copy()

    st.caption(f"{len(secs):,} sections across {len(filtered_ids):,} papers")

    col_left, col_right = st.columns(2)

    with col_left:
        st.subheader("Top canonical section keys")
        top_canon = (
            secs[secs["canonical"] != ""]
            ["canonical"].value_counts().head(20).reset_index()
        )
        top_canon.columns = ["canonical", "count"]
        fig = px.bar(
            top_canon, x="count", y="canonical", orientation="h",
            labels={"count": "Occurrences", "canonical": ""},
            color_discrete_sequence=["#4C72B0"],
        )
        fig.update_layout(yaxis={"categoryorder": "total ascending"}, margin=dict(t=10, b=10), height=420)
        st.plotly_chart(fig, use_container_width=True)

    with col_right:
        st.subheader("Section level distribution")
        level_counts = secs["level"].value_counts().sort_index().reset_index()
        level_counts.columns = ["level", "count"]
        level_counts["label"] = level_counts["level"].map({1: "h1 (section)", 2: "h2 (subsection)", 3: "h3 (subsubsection)"})
        fig = px.bar(
            level_counts, x="label", y="count",
            labels={"label": "Level", "count": "Count"},
            color_discrete_sequence=["#55A868"],
        )
        fig.update_layout(margin=dict(t=10, b=10), height=420)
        st.plotly_chart(fig, use_container_width=True)

    st.divider()

    col_left, col_right = st.columns(2)

    with col_left:
        st.subheader("Section text length by backend")
        fig = px.violin(
            secs[secs["text_len"] > 0],
            x="backend", y="text_len",
            color="backend", color_discrete_map=BACKEND_COLOURS,
            box=True, points=False,
            labels={"text_len": "Characters", "backend": "Backend"},
        )
        fig.update_layout(showlegend=False, margin=dict(t=10, b=10), height=360)
        st.plotly_chart(fig, use_container_width=True)

    with col_right:
        st.subheader("Sections vs abstract length")
        scatter_df = df[(df["num_sections"] > 0) & (df["abstract_len"] > 0)]
        fig = px.scatter(
            scatter_df, x="abstract_len", y="num_sections",
            color="backend", color_discrete_map=BACKEND_COLOURS,
            opacity=0.5, size_max=6,
            labels={"abstract_len": "Abstract length (chars)", "num_sections": "Sections"},
            hover_data=["arxiv_id", "title"],
        )
        fig.update_layout(margin=dict(t=10, b=10), height=360)
        st.plotly_chart(fig, use_container_width=True)

    st.divider()

    st.subheader("Papers with the most sections")
    top_papers = (
        df[df["num_sections"] > 0]
        [["arxiv_id", "title", "year", "backend", "num_sections", "primary_category"]]
        .sort_values("num_sections", ascending=False)
        .head(20)
        .rename(columns={"primary_category": "category", "num_sections": "#sections"})
        .reset_index(drop=True)
    )
    st.dataframe(top_papers, use_container_width=True, hide_index=True)


# ── App entry point ────────────────────────────────────────────────────────────

def main() -> None:
    if not DB_PATH.exists():
        st.error(f"Database not found: `{DB_PATH}`")
        st.info("Run `uv run python scripts/download_corpus.py` to create it, or pass `--db <path>`.")
        st.stop()

    df = load_data(str(DB_PATH))
    secs_df = load_all_sections(str(DB_PATH))

    st.title("📄 arXiv Corpus Explorer")
    st.caption(f"Loaded **{len(df):,} papers** from `{DB_PATH}`")

    filtered = render_sidebar(df)

    tab1, tab2, tab3 = st.tabs(["📊 Overview", "🔍 Browse Papers", "📑 Section Analysis"])
    with tab1:
        tab_overview(filtered)
    with tab2:
        tab_browse(filtered)
    with tab3:
        tab_sections(filtered, secs_df)


if __name__ == "__main__":
    main()
