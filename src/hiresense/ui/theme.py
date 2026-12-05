"""Visual theme for the HireSense workspace.

A restrained navy sidebar, off-white canvas, white cards and a single teal
accent. No decorative charts or gradients; typography and spacing carry the
hierarchy.
"""

from __future__ import annotations

import streamlit as st

_CSS = """
:root {
    --hs-navy: #0b1526;
    --hs-navy-soft: #111f33;
    --hs-charcoal: #1f2937;
    --hs-accent: #0f766e;
    --hs-accent-soft: #ccfbf1;
    --hs-bg: #f4f6f9;
    --hs-card: #ffffff;
    --hs-border: #e3e9f1;
    --hs-muted: #64748b;
}

html, body, [class*="css"] {
    font-family: "Inter", "Segoe UI", -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
}

.stApp {
    background: var(--hs-bg);
}

.block-container {
    padding-top: 1.7rem;
    padding-bottom: 3rem;
    max-width: 1280px;
}

[data-testid="stHeader"] {
    background: transparent !important;
    border: 0 !important;
    box-shadow: none !important;
}

[data-testid="stAppDeployButton"] {
    display: none !important;
}

#MainMenu, footer {
    visibility: hidden;
}

h1, h2, h3, h4 {
    color: var(--hs-navy);
    letter-spacing: -0.02em;
}

p, label, span, div {
    color: inherit;
}

/* ---------------------------------------------------------------- sidebar */
[data-testid="stSidebar"] {
    background: var(--hs-navy);
    border-right: 1px solid rgba(255, 255, 255, 0.06);
}

[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
    padding-top: 1.1rem;
}

[data-testid="stSidebar"] * {
    color: #cbd5e1;
}

[data-testid="stSidebar"] .stButton > button {
    width: 100%;
    justify-content: flex-start;
    background: transparent;
    border: 1px solid transparent;
    color: #cbd5e1;
    font-weight: 550;
    border-radius: 9px;
    padding: 0.55rem 0.75rem;
    box-shadow: none;
}

[data-testid="stSidebar"] .stButton > button:hover {
    background: rgba(255, 255, 255, 0.06);
    color: #ffffff;
    border-color: rgba(255, 255, 255, 0.08);
}

[data-testid="stSidebar"] .stButton > button[kind="primary"],
[data-testid="stSidebar"] button[data-testid="stBaseButton-primary"] {
    background: #0f766e;
    border-color: #0f766e;
    color: #ffffff;
}

[data-testid="stSidebar"] .stButton > button[kind="primary"]:hover {
    background: #0d9488;
    border-color: #0d9488;
}

/* ---------------------------------------------------------------- buttons */
.stButton > button, .stFormSubmitButton > button, .stDownloadButton > button {
    border-radius: 9px;
    border: 1px solid #d7dee8;
    background: #ffffff;
    color: var(--hs-navy);
    font-weight: 600;
    padding: 0.48rem 0.95rem;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    transition: border-color 120ms ease, background 120ms ease;
}

.stButton > button:hover, .stFormSubmitButton > button:hover {
    border-color: #94a3b8;
    color: var(--hs-navy);
    background: #f8fafc;
}

.stButton > button[kind="primary"],
.stFormSubmitButton > button[kind="primary"],
button[data-testid="stBaseButton-primary"] {
    background: var(--hs-accent);
    border-color: var(--hs-accent);
    color: #ffffff;
}

.stButton > button[kind="primary"]:hover,
.stFormSubmitButton > button[kind="primary"]:hover {
    background: #0d9488;
    border-color: #0d9488;
    color: #ffffff;
}

/* ---------------------------------------------------------------- inputs */
.stTextInput input, .stTextArea textarea, .stNumberInput input {
    border-radius: 9px;
    border-color: #d7dee8;
    background: #ffffff;
}

.stTextInput input:focus, .stTextArea textarea:focus {
    border-color: var(--hs-accent);
    box-shadow: 0 0 0 1px var(--hs-accent);
}

div[data-baseweb="select"] > div {
    border-radius: 9px;
    border-color: #d7dee8;
    background: #ffffff;
}

div[data-testid="stVerticalBlockBorderWrapper"] {
    background: #ffffff;
    border: 1px solid var(--hs-border);
    border-radius: 14px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}

/* ---------------------------------------------------------------- typography */
.hs-eyebrow {
    font-size: 0.68rem;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--hs-accent);
    font-weight: 750;
    margin-bottom: 0.4rem;
}

.hs-page-title {
    font-size: 1.9rem;
    line-height: 1.15;
    font-weight: 720;
    color: var(--hs-navy);
    margin: 0;
}

.hs-page-sub {
    color: var(--hs-muted);
    font-size: 0.92rem;
    margin-top: 0.35rem;
    max-width: 46rem;
}

.hs-section-title {
    font-size: 1.02rem;
    font-weight: 700;
    color: var(--hs-navy);
    margin: 0;
}

.hs-section-sub {
    color: var(--hs-muted);
    font-size: 0.82rem;
    margin-top: 0.2rem;
}

.hs-muted {
    color: var(--hs-muted);
    font-size: 0.84rem;
}

.hs-mono {
    font-variant-numeric: tabular-nums;
}

/* ---------------------------------------------------------------- cards */
.hs-metric {
    background: #ffffff;
    border: 1px solid var(--hs-border);
    border-radius: 14px;
    padding: 1.05rem 1.15rem;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
    min-height: 116px;
}

.hs-metric-label {
    font-size: 0.72rem;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--hs-muted);
    font-weight: 700;
}

.hs-metric-value {
    font-size: 2rem;
    font-weight: 720;
    color: var(--hs-navy);
    line-height: 1.1;
    margin-top: 0.35rem;
    font-variant-numeric: tabular-nums;
}

.hs-metric-help {
    color: var(--hs-muted);
    font-size: 0.76rem;
    margin-top: 0.35rem;
}

.hs-empty {
    background: #ffffff;
    border: 1px dashed #c8d3e1;
    border-radius: 14px;
    padding: 2.1rem 1.5rem;
    text-align: center;
}

.hs-empty-icon {
    width: 44px;
    height: 44px;
    border-radius: 12px;
    background: var(--hs-accent-soft);
    color: #115e59;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-size: 1.25rem;
    font-weight: 700;
    margin-bottom: 0.8rem;
}

.hs-empty-title {
    font-size: 1.02rem;
    font-weight: 700;
    color: var(--hs-navy);
}

.hs-empty-body {
    color: var(--hs-muted);
    font-size: 0.87rem;
    max-width: 34rem;
    margin: 0.35rem auto 0 auto;
}

/* ---------------------------------------------------------------- badges and chips */
.hs-badge {
    display: inline-block;
    border-radius: 999px;
    padding: 0.18rem 0.55rem;
    font-size: 0.72rem;
    font-weight: 650;
    border: 1px solid transparent;
    white-space: nowrap;
}

.hs-badge-success { background: #dcfce7; color: #166534; border-color: #bbf7d0; }
.hs-badge-warning { background: #fef3c7; color: #92400e; border-color: #fde68a; }
.hs-badge-danger { background: #fee2e2; color: #991b1b; border-color: #fecaca; }
.hs-badge-info { background: #ccfbf1; color: #115e59; border-color: #99f6e4; }
.hs-badge-neutral { background: #eef2f7; color: #334155; border-color: #dbe3ed; }

.hs-chip {
    display: inline-block;
    background: #f8fafc;
    color: #334155;
    border: 1px solid #e2e8f0;
    border-radius: 999px;
    padding: 0.14rem 0.55rem;
    font-size: 0.75rem;
    margin: 0 0.35rem 0.35rem 0;
}

.hs-chip-accent {
    background: #f0fdfa;
    color: #115e59;
    border-color: #99f6e4;
}

/* ---------------------------------------------------------------- tables */
.hs-table-wrap {
    overflow-x: auto;
    border: 1px solid var(--hs-border);
    border-radius: 12px;
    background: #ffffff;
}

table.hs-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.87rem;
}

table.hs-table th {
    text-align: left;
    background: #f8fafc;
    color: #475569;
    font-size: 0.68rem;
    letter-spacing: 0.07em;
    text-transform: uppercase;
    padding: 0.65rem 0.95rem;
    border-bottom: 1px solid var(--hs-border);
    white-space: nowrap;
}

table.hs-table td {
    padding: 0.72rem 0.95rem;
    border-bottom: 1px solid #f1f5f9;
    color: var(--hs-navy);
    vertical-align: middle;
}

table.hs-table tr:last-child td {
    border-bottom: none;
}

table.hs-table td.hs-num {
    font-variant-numeric: tabular-nums;
    font-weight: 650;
}

/* ---------------------------------------------------------------- job cards */
.hs-job-title {
    font-size: 1.02rem;
    font-weight: 700;
    color: var(--hs-navy);
}

.hs-job-meta {
    color: var(--hs-muted);
    font-size: 0.82rem;
    margin-top: 0.2rem;
}

.hs-job-count {
    color: #334155;
    font-size: 0.82rem;
    font-weight: 600;
}

.hs-description {
    color: #334155;
    font-size: 0.9rem;
    line-height: 1.6;
    white-space: normal;
}

.hs-divider {
    height: 1px;
    background: #eef2f7;
    margin: 0.9rem 0;
}

/* ---------------------------------------------------------------- profile fields */
.hs-field {
    margin-bottom: 0.65rem;
}

.hs-field-label {
    font-size: 0.66rem;
    letter-spacing: 0.09em;
    text-transform: uppercase;
    color: var(--hs-muted);
    font-weight: 700;
}

.hs-field-value {
    color: var(--hs-navy);
    font-size: 0.92rem;
    margin-top: 0.12rem;
    overflow-wrap: anywhere;
}

.hs-field-missing {
    color: #9a3412;
    font-size: 0.86rem;
    font-weight: 600;
}

.hs-field-note {
    color: var(--hs-muted);
    font-size: 0.76rem;
    margin-top: 0.18rem;
}

.hs-evidence {
    border-left: 3px solid #99f6e4;
    background: #f0fdfa;
    color: #334155;
    font-size: 0.82rem;
    line-height: 1.5;
    padding: 0.45rem 0.65rem;
    border-radius: 0 8px 8px 0;
    margin-top: 0.5rem;
}

.hs-brand {
    display: flex;
    align-items: center;
    gap: 0.7rem;
    padding: 0.35rem 0.55rem 1.15rem 0.55rem;
}

.hs-logo {
    width: 36px;
    height: 36px;
    border-radius: 10px;
    background: #0f766e;
    color: #ffffff;
    display: flex;
    align-items: center;
    justify-content: center;
    font-weight: 750;
    font-size: 1rem;
}

.hs-brand-name {
    color: #ffffff;
    font-weight: 700;
    font-size: 0.98rem;
    line-height: 1.15;
}

.hs-brand-sub {
    color: #94a3b8;
    font-size: 0.72rem;
    margin-top: 0.1rem;
}

.hs-nav-label {
    color: #64748b;
    font-size: 0.64rem;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    font-weight: 700;
    padding: 0 0.7rem 0.4rem 0.7rem;
}

.hs-sidebar-card {
    margin-top: 1.2rem;
    padding: 0.85rem;
    border-radius: 11px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.07);
}

.hs-sidebar-card-title {
    color: #e2e8f0;
    font-size: 0.78rem;
    font-weight: 650;
}

.hs-sidebar-card-body {
    color: #94a3b8;
    font-size: 0.72rem;
    line-height: 1.45;
    margin-top: 0.2rem;
}

.hs-sidebar-foot {
    color: #64748b;
    font-size: 0.7rem;
    padding: 0.7rem;
    line-height: 1.5;
}

/* Keep the main column readable on narrow screens. */
@media (max-width: 900px) {
    .block-container { padding-left: 1rem; padding-right: 1rem; }
    .hs-page-title { font-size: 1.55rem; }
}
"""


def inject() -> None:
    """Inject the workspace CSS once per Streamlit render."""
    st.markdown(f"<style>{_CSS}</style>", unsafe_allow_html=True)
