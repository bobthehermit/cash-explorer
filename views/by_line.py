"""By line -- statewide view of one cash report line.

Answers "who is reporting Line N, and who isn't?" for the fiscal year and
quarter picked in the sidebar. The Portfolio view shows it as its second tab.

Every entity that filed recently lands in one of three groups:

  Reported      filed this quarter, and Line N is non-zero in at least one
                fund in scope
  Zero / blank  filed this quarter, but Line N is zero or empty in every fund
                in scope
  No filing     filed something in this fiscal year or the one before, but
                nothing parsed for this quarter

Data shape it relies on: cash_lines has one row per
entity x filing x fund x line (line_no 1-12), with the amount as entered.
"""

import numpy as np
import pandas as pd
import streamlit as st

from lib.style import fy_label, metrics

# Line names as the SBB template prints them. Hard-coded on purpose: the app
# loads only the columns it needs (see COLS in lib/data.py), and line_label is
# not one of them.
LINE_NAMES = {
    1: "Total Cash Balance (prior year end)",
    2: "Current Year Revenue to Date",
    3: "Prior Year Warrants Voided",
    4: "Total Resources to Date",
    5: "Current Year Expenditures to Date",
    6: "Permanent Cash Transfers/Reversions",
    7: "Total Cash",
    8: "Payroll Liabilities",
    9: "Adjustments",
    10: "Total Reconciled Cash Balance",
    11: "Total Outstanding Loans",
    12: "Total Ending Cash",
}

# The sign column on the template ("+", "-", "+OR-"). Only lines with one
# fixed sign are listed. Line 5 is "-" because the template ADDS it
# (Line 7 = Line 4 + Line 5 + Line 6), so expenditures go in as negatives.
EXPECTED_SIGN = {2: 1, 3: 1, 5: -1, 8: 1}

# Lines the template calculates. Every filer shows a value, so "who reports
# it" is less telling here than on the entered lines.
FORMULA_LINES = {4, 7, 10, 12}

STATUSES = ["Reported", "Zero / blank", "No filing"]


# ---------------------------------------------------------------- helpers

def _short_money(x):
    """$4,009,774,025 -> $4.01B so it fits a metric card."""
    if x is None or pd.isna(x):
        return "--"
    a = abs(x)
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"${x / div:,.2f}{suf}"
    return f"${x:,.0f}"


def _prior_period(fy, q):
    """The quarter before (fy, q). Q1's prior is the previous FY's Q4."""
    return (fy, q - 1) if q > 1 else (fy - 1, 4)


def _one_filing_per_entity(per):
    """Keep only each entity's latest filing inside one quarter.

    Monthly filers can have up to three workbooks per quarter, and a misfiled
    workbook can put a second file in the same cell. Adding them together
    would double-count, so keep the one with the latest period month.
    Returns (rows kept, number of entities that had more than one filing).
    """
    if per.empty:
        return per, 0
    cols = ["EntityKey", "source_file"] + (["period_month"] if "period_month" in per else [])
    files = per[cols].drop_duplicates(["EntityKey", "source_file"])
    n_multi = int((files.groupby("EntityKey", observed=True).size() > 1).sum())
    keep = (files.sort_values(cols[2:] + ["source_file"], na_position="first")
                 .drop_duplicates("EntityKey", keep="last"))
    rows = per.merge(keep[["EntityKey", "source_file"]], on=["EntityKey", "source_file"])
    return rows, n_multi


def _quarter_slice(lines, fy, q):
    """All rows for one fiscal year and quarter, one filing per entity."""
    per = lines[(lines["FiscalYearKey"] == fy) & (lines["PeriodOrder"] == q)].copy()
    per["EntityKey"] = per["EntityKey"].astype(str)   # category -> plain text
    return _one_filing_per_entity(per)


def _line_rows(per, line_no, funds):
    """Rows for one line, limited to the funds in scope (None = all funds)."""
    ln = per[per["line_no"] == line_no]
    if funds is not None:
        ln = ln[ln["fund_code"].isin(funds)]
    ln = ln.copy()
    ln["amount"] = ln["amount"].fillna(0).round(2)
    return ln


def _summarise(ln, line_no):
    """One row per entity: line total, which funds carry an amount, wrong signs."""
    nz = ln[ln["amount"] != 0]
    join = lambda s: ", ".join(str(int(f)) for f in sorted(s.unique()))
    out = pd.DataFrame({"total": ln.groupby("EntityKey")["amount"].sum()})
    out["n_funds"] = nz.groupby("EntityKey")["fund_code"].nunique()
    out["funds"] = nz.groupby("EntityKey")["fund_code"].apply(join)
    sign = EXPECTED_SIGN.get(line_no)
    if sign:
        wrong = nz[np.sign(nz["amount"]) == -sign]
        out["wrong_sign"] = wrong.groupby("EntityKey")["fund_code"].apply(join)
    else:
        out["wrong_sign"] = None
    out["n_funds"] = out["n_funds"].fillna(0).astype(int)
    return out


# ---------------------------------------------------------------- view

def render(ctx):
    lines, fy, q = ctx.lines, ctx.fy, ctx.q

    # ---- controls
    c1, c2, c3 = st.columns([2.2, 1.4, 2])
    line_no = c1.selectbox("Line", list(LINE_NAMES), index=7,   # Line 8
                           format_func=lambda n: f"Line {n} · {LINE_NAMES[n]}",
                           key="byline_line")
    scope = c2.selectbox("Funds", ["All funds", "Operational (11000)", "Choose funds"],
                         key="byline_scope")
    funds = None
    if scope == "Operational (11000)":
        funds = [11000]
    elif scope == "Choose funds":
        fy_funds = sorted(int(f) for f in
                          lines.loc[lines["FiscalYearKey"] == fy, "fund_code"].dropna().unique())
        funds = c3.multiselect("Fund codes", fy_funds, default=[11000], key="byline_funds")
        if not funds:
            st.info("Pick at least one fund code.")
            return

    # ---- this quarter
    per, n_multi = _quarter_slice(lines, fy, q)
    if per.empty:
        st.warning(f"No filings parsed for {fy_label(fy)} Q{q}.")
        return
    filers = pd.Index(sorted(per["EntityKey"].unique()), name="EntityKey")
    ln = _line_rows(per, line_no, funds)
    cur = _summarise(ln, line_no).reindex(filers)
    cur["n_funds"] = cur["n_funds"].fillna(0).astype(int)
    cur["Status"] = np.where(cur["n_funds"] > 0, "Reported", "Zero / blank")

    # ---- entities that filed lately but not this quarter
    recent = lines.loc[lines["FiscalYearKey"].isin([fy, fy - 1]), "EntityKey"]
    recent = set(recent.dropna().astype(str).unique())
    missing = pd.Index(sorted(recent - set(filers)), name="EntityKey")
    tbl = pd.concat([cur, pd.DataFrame({"Status": "No filing"}, index=missing)])

    # ---- the quarter before, for "did they stop?"
    pfy, pq = _prior_period(fy, q)
    prev, _ = _quarter_slice(lines, pfy, pq)
    prior = _summarise(_line_rows(prev, line_no, funds), line_no) if not prev.empty else None
    if prior is not None:
        tbl["prior"] = prior["total"]
        was_reported = prior["n_funds"].reindex(tbl.index).fillna(0) > 0
    else:
        tbl["prior"] = np.nan
        was_reported = pd.Series(False, index=tbl.index)

    notes = pd.Series("", index=tbl.index)
    stopped = (tbl["Status"] != "Reported") & was_reported
    notes[stopped] = f"Reported in {fy_label(pfy)} Q{pq}"
    filed_prior = tbl.index.isin(prior.index) if prior is not None else np.zeros(len(tbl), bool)
    started = (tbl["Status"] == "Reported") & ~was_reported & filed_prior
    notes[started] = f"New since {fy_label(pfy)} Q{pq}"
    notes[(tbl["Status"] != "No filing") & ~filed_prior] = f"No {fy_label(pfy)} Q{pq} filing"
    ws = tbl["wrong_sign"].fillna("")
    sign_word = "negative" if EXPECTED_SIGN.get(line_no) == 1 else "positive"
    has_ws = ws != ""
    notes[has_ws] = notes[has_ws] + "; " + f"{sign_word} in " + ws[has_ws]
    notes = notes.str.strip("; ")

    # ---- headline numbers
    n_filed = len(filers)
    n_rep = int((tbl["Status"] == "Reported").sum())
    n_zero = int((tbl["Status"] == "Zero / blank").sum())
    n_stop = int(stopped[tbl["Status"] == "Zero / blank"].sum())
    n_miss = len(missing)
    metrics([
        (f"Reporting line {line_no}", f"{n_rep}", False,
         f"{n_rep / n_filed:.0%} of {n_filed} filers" if n_filed else None),
        ("Zero / blank", f"{n_zero}", n_stop > 0,
         f"{n_stop} reported it in {fy_label(pfy)} Q{pq}" if prior is not None else None),
        ("No filing this quarter", f"{n_miss}", False,
         f"filed in {fy_label(fy - 1)} or {fy_label(fy)}"),
        (f"Line {line_no} statewide", _short_money(ln["amount"].sum()), False,
         scope.lower() if scope != "Choose funds" else f"{len(funds)} funds"),
    ])

    if line_no in FORMULA_LINES:
        st.caption(f"Line {line_no} is calculated by the template, so nearly every "
                   "filer shows a value. The entered lines (1-3, 5, 6, 8, 9, 11) "
                   "say more about who is reporting what.")
    if n_multi:
        st.caption(f"{n_multi} entities had more than one workbook in {fy_label(fy)} Q{q} "
                   "(monthly filers or misfiled copies); each is counted once, "
                   "from its latest workbook.")

    # ---- by fund
    nz = ln[ln["amount"] != 0]
    if not nz.empty:
        st.subheader("Which funds carry it")
        byf = (nz.groupby("fund_code")
                 .agg(Entities=("EntityKey", "nunique"), Total=("amount", "sum"))
                 .sort_values("Entities", ascending=False))
        byf.index = byf.index.astype(int).astype(str)
        left, right = st.columns([3, 2])
        with left:
            # With horizontal=True Streamlit keeps x_label on the category
            # (fund) axis, so the labels read "backwards" here on purpose.
            st.bar_chart(byf["Entities"], horizontal=True, height=max(220, 26 * len(byf)),
                         x_label="Fund", y_label="Entities reporting", color="#245d62")
        with right:
            st.dataframe(byf.reset_index().rename(columns={"fund_code": "Fund"}),
                         hide_index=True, width="stretch",
                         height=min(36 * (len(byf) + 1) + 4, 420),
                         column_config={"Total": st.column_config.NumberColumn(format="dollar")})

    # ---- the list
    st.subheader("Entities")
    f1, f2 = st.columns([2, 2])
    show_status = f1.multiselect("Show", STATUSES, default=STATUSES, key="byline_status")
    kw = f2.text_input("Search entity", key="byline_kw", placeholder="name or PED number")

    out = pd.DataFrame({
        "Entity": tbl.index.map(ctx.label),
        "Status": tbl["Status"],
        f"Line {line_no}": tbl["total"],
        f"{fy_label(pfy)} Q{pq}": tbl["prior"],
        "Note": notes,
        "Funds with an amount": tbl["funds"].fillna(""),
    }).reset_index(drop=True)
    out["_s"] = out["Status"].map({s: i for i, s in enumerate(STATUSES)})
    out["_a"] = out[f"Line {line_no}"].abs()
    out = (out.sort_values(["_s", "_a", "Entity"], ascending=[True, False, True])
              .drop(columns=["_s", "_a"]))
    out = out[out["Status"].isin(show_status)]
    if kw:
        out = out[out["Entity"].str.contains(kw, case=False, na=False, regex=False)]

    money_col = st.column_config.NumberColumn(format="dollar")
    st.dataframe(out, hide_index=True, width="stretch", height=460,
                 column_config={f"Line {line_no}": money_col,
                                f"{fy_label(pfy)} Q{pq}": money_col})
    st.download_button(
        "Download this list", out.to_csv(index=False).encode("utf-8-sig"),
        f"line{line_no}_{fy_label(fy)}_Q{q}.csv", "text/csv", key="byline_dl")

    # ---- drill-down grid
    if not nz.empty:
        with st.expander("Entity × fund detail"):
            grid = nz.pivot_table(index="EntityKey", columns="fund_code",
                                  values="amount", aggfunc="sum")
            grid.columns = [str(int(c)) for c in grid.columns]
            grid.index = grid.index.map(ctx.label)
            grid.index.name = "Entity"
            st.dataframe(grid, width="stretch", height=420,
                         column_config={c: st.column_config.NumberColumn(format="dollar")
                                        for c in grid.columns})
            st.caption("Only entities and funds with a non-zero amount on this line.")
