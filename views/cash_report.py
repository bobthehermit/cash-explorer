"""Cash report -- the SBB cash report form, filled in from the parquet.

Portfolio's third tab. Lays Lines 1-12 x 35 funds out the way the template's
CASH REPORT sheet does: four stacked blocks of nine funds, Grand Total at the
end. Scope is either Statewide (every filer added together) or one LEA.

How it is built, top to bottom:
  1. Take one filing per entity for the sidebar's FY and quarter
     (by_line._quarter_slice -- same rule as the By line tab).
  2. Pivot to a 12-line x 35-fund grid of amounts, plus a grid of how many
     entities have a non-zero amount in each cell.
  3. Draw each block as an HTML table (st.dataframe can't do the two-row
     fund headers or the total-line styling the paper form has).
  4. Write the same grid to .xlsx with openpyxl for the download.
"""

import html
import io
from datetime import date

import pandas as pd
import streamlit as st

from lib.style import fy_label
from views.by_line import LINE_NAMES, _quarter_slice

# The template's four blocks, left to right, as (fund, group, name).
# group is the banner the template prints above some funds (FEDERAL, STATE ...).
BLOCKS = [
    [(11000, "", "Operational"), (12000, "", "Teacherage"), (13000, "", "Transportation"),
     (14000, "", "Inst. materials"), (15100, "", "Impact aid operational"),
     (15200, "", "Local revenue operational"), (21000, "", "Food services"),
     (21100, "", "Universal free lunch (state)"), (22000, "", "Athletics")],
    [(23000, "", "Non-instruct."), (24000, "Federal", "Flowthrough"), (25000, "Federal", "Direct"),
     (26000, "", "Local grants"), (27000, "State", "Flowthrough"), (28000, "State", "Direct"),
     (29000, "", "Local or state"), (31100, "", "Bond building"),
     (31120, "", "Teacherage bond building")],
    [(31200, "", "Public school capital outlay"), (31300, "Special capital outlay", "Local"),
     (31400, "Special capital outlay", "State"), (31500, "Special capital outlay", "Federal"),
     (31600, "Capital improvements", "HB 33"), (31700, "Capital improvements", "SB9 - state"),
     (31701, "Capital improvements", "SB9 - local"),
     (31703, "Capital improvements", "SB9 - state match"),
     (31800, "Capital improvements", "Energy efficiency")],
    [(31900, "", "Ed. tech equip act"), (32100, "", "PSCOC 20%"), (41000, "Debt service", "GO bond"),
     (41200, "Debt service", "Teacherage bond"), (41800, "Debt service", "Energy efficiency bond"),
     (42000, "Debt service", "Deferred sick leave"), (43000, "Debt service", "Ed tech bond"),
     (60000, "", "Enterprise"), ("TOTAL", "", "Grand total")],
]
ALL_FUNDS = [f for b in BLOCKS for f, _, _ in b if f != "TOTAL"]

# Sign column on the form. "=" lines are template formulas.
SIGNS = {1: "+/−", 2: "+", 3: "+", 4: "=", 5: "−", 6: "+/−",
         7: "=", 8: "+", 9: "+/−", 10: "=", 11: "+/−", 12: "="}
TOTAL_LINES = {4, 7, 10, 12}

TEAL, CORAL, MUTED = "#245d62", "#c64c43", "#8a8a84"


# ---------------------------------------------------------------- dates

def _period_end(fy, q):
    """FY26 Q1 -> 2025-09-30 ... FY26 Q4 -> 2026-06-30."""
    return {1: date(fy - 1, 9, 30), 2: date(fy - 1, 12, 31),
            3: date(fy, 3, 31), 4: date(fy, 6, 30)}[q]


def _line_label(n, fy, q):
    """The form's wording, with the dates the template fills in."""
    end = _period_end(fy, q).strftime("%m/%d/%Y")
    return {1: f"Total Cash Balance 06/30/{fy - 1}",
            4: f"Total Resources to Date for Current Year {end}",
            7: f"Total Cash {end}",
            10: f"Total Reconciled Cash Balance {end}",
            12: f"Total Ending Cash {end}"}.get(n, LINE_NAMES[n])


# ---------------------------------------------------------------- data

def _grids(rows):
    """rows -> (amounts, counts): 12 lines x funds, plus a TOTAL column.

    amounts  sum of amount per line and fund
    counts   entities with a non-zero amount in that cell
    """
    rows = rows.assign(amount=rows["amount"].fillna(0).round(2))
    amt = rows.pivot_table(index="line_no", columns="fund_code", values="amount",
                           aggfunc="sum")
    nz = rows[rows["amount"] != 0]
    cnt = nz.pivot_table(index="line_no", columns="fund_code", values="EntityKey",
                         aggfunc="nunique")
    idx = pd.Index(range(1, 13), name="line_no")
    amt = amt.reindex(index=idx, columns=ALL_FUNDS)
    cnt = cnt.reindex(index=idx, columns=ALL_FUNDS)
    amt["TOTAL"] = amt.sum(axis=1, min_count=1)
    amt = amt.round(2)   # sums of cents pick up float noise (-8494916.200000001)
    cnt["TOTAL"] = nz.groupby("line_no")["EntityKey"].nunique().reindex(idx)
    return amt, cnt


# ---------------------------------------------------------------- HTML

CSS = f"""
<style>
.cr-wrap {{ overflow-x: auto; margin-bottom: 1.4rem; }}
table.cr {{ border-collapse: collapse; font-size: 12px; width: 100%; }}
table.cr th, table.cr td {{ border: 0.5px solid #e3e3dd; padding: 3px 5px; }}
table.cr th {{ background: #f4f3ef; font-weight: 600; text-align: center; vertical-align: bottom; }}
table.cr tr.grp th {{ background: {TEAL}; color: #fff; font-size: 10.5px;
                      letter-spacing: .05em; text-transform: uppercase; }}
table.cr tr.grp th.blank {{ background: transparent; border: 0; }}
table.cr tr.name th {{ font-size: 10.5px; text-transform: uppercase; letter-spacing: .03em;
                       color: #3d3d3a; min-width: 70px; }}
table.cr tr.code th {{ color: {TEAL}; font-size: 12px; }}
table.cr td.lbl {{ min-width: 150px; max-width: 190px; line-height: 1.25; }}
table.cr td.ln {{ color: {MUTED}; white-space: nowrap; width: 1%; text-align: right; }}
table.cr td.sg {{ color: {MUTED}; text-align: center; width: 1%; white-space: nowrap; }}
table.cr td.num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
table.cr td.neg {{ color: {CORAL}; }}
table.cr td.zero {{ color: #c9c9c3; }}
table.cr tr.tot td {{ font-weight: 600; background: #fbfaf7; }}
table.cr tr.tot td.ln, table.cr tr.tot td.lbl {{ color: {TEAL}; }}
table.cr td.gt {{ background: #eef3f2 !important; }}
table.cr tr.sub td {{ font-style: italic; color: {MUTED}; font-size: 11px; background: #fff;
                      border-left: 0; border-right: 0; }}
table.cr .cnt {{ display: block; font-size: 10px; color: {MUTED}; font-weight: 400; }}
</style>
"""


def _fmt(v, decimals):
    if pd.isna(v):
        return "", "zero"
    if round(v, 2) == 0:
        return "–", "zero"
    return f"{v:,.{decimals}f}", "neg" if v < 0 else ""


def _block_html(block, amt, cnt, fy, q, decimals, show_counts):
    e = html.escape
    out = ['<div class="cr-wrap"><table class="cr">']

    # banner row: merge neighbours that share a group
    groups, prev = [], None
    for _, g, _ in block:
        if groups and g == prev:
            groups[-1][1] += 1
        else:
            groups.append([g, 1])
        prev = g
    out.append('<tr class="grp"><th class="blank" colspan="3"></th>')
    for g, span in groups:
        cls = "" if g else ' class="blank"'
        out.append(f'<th{cls} colspan="{span}">{e(g)}</th>')
    out.append("</tr>")

    out.append('<tr class="name"><th colspan="3" style="text-align:left">Line</th>')
    out += [f"<th>{e(n)}</th>" for _, _, n in block]
    out.append("</tr>")
    out.append('<tr class="code"><th colspan="3"></th>')
    out += [f"<th>{'' if f == 'TOTAL' else f}</th>" for f, _, _ in block]
    out.append("</tr>")

    for n in range(1, 13):
        if n == 8:
            out.append(f'<tr class="sub"><td colspan="{3 + len(block)}">'
                       "Other reconciling items</td></tr>")
        cls = ' class="tot"' if n in TOTAL_LINES else ""
        out.append(f'<tr{cls}><td class="ln">{n}</td>'
                   f'<td class="lbl">{e(_line_label(n, fy, q))}</td>'
                   f'<td class="sg">{SIGNS[n]}</td>')
        for f, _, _ in block:
            text, kind = _fmt(amt.at[n, f], decimals)
            extra = " gt" if f == "TOTAL" else ""
            c = cnt.at[n, f]
            sub = (f'<span class="cnt">{int(c)}</span>'
                   if show_counts and pd.notna(c) else "")
            out.append(f'<td class="num {kind}{extra}">{text}{sub}</td>')
        out.append("</tr>")
    out.append("</table></div>")
    return "".join(out)


# ---------------------------------------------------------------- Excel

def _xlsx(amt, cnt, labels, title, subtitle, with_counts):
    """The same four-block layout as a workbook. Sheet 2 = filer counts."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    teal = PatternFill("solid", fgColor="245D62")
    head = PatternFill("solid", fgColor="F4F3EF")
    thin = Side(style="thin", color="D9D9D3")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="bottom", wrap_text=True)

    wb = Workbook()
    sheets = [("Cash report", amt, '#,##0.00;[Red]-#,##0.00;"-"')]
    if with_counts:
        sheets.append(("Filer counts", cnt, '0;-0;""'))
    for i, (name, grid, numfmt) in enumerate(sheets):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = name
        ws["A1"] = title
        ws["A1"].font = Font(bold=True, size=14, color="245D62")
        ws["A2"] = subtitle if i == 0 else subtitle + " · entities with a non-zero amount"
        ws["A2"].font = Font(italic=True, color="808080")
        ws.column_dimensions["A"].width = 8
        ws.column_dimensions["B"].width = 44
        ws.column_dimensions["C"].width = 5
        for col in "DEFGHIJKL":
            ws.column_dimensions[col].width = 16

        r = 4
        for block in BLOCKS:
            for j, (f, g, n) in enumerate(block):
                c = 4 + j
                ws.cell(r, c, g.upper() or None).fill = teal if g else PatternFill()
                ws.cell(r, c).font = Font(bold=True, color="FFFFFF", size=9)
                ws.cell(r, c).alignment = center
                ws.cell(r + 1, c, n.upper()).fill = head
                ws.cell(r + 1, c).font = Font(bold=True, size=9)
                ws.cell(r + 1, c).alignment = center
                ws.cell(r + 2, c, None if f == "TOTAL" else f).fill = head
                ws.cell(r + 2, c).font = Font(bold=True, color="245D62")
                ws.cell(r + 2, c).alignment = center
            ws.row_dimensions[r + 1].height = 28
            r += 3
            for n in range(1, 13):
                bold = n in TOTAL_LINES
                ws.cell(r, 1, f"Line {n}")
                ws.cell(r, 2, labels[n])
                ws.cell(r, 3, SIGNS[n]).alignment = Alignment(horizontal="center")
                for j, (f, _, _) in enumerate(block):
                    v = grid.at[n, f]
                    cell = ws.cell(r, 4 + j, None if pd.isna(v) else float(v))
                    cell.number_format = numfmt
                    cell.border = box
                    if f == "TOTAL":
                        cell.fill = PatternFill("solid", fgColor="EEF3F2")
                for c in range(1, 4 + len(block)):
                    ws.cell(r, c).font = Font(bold=bold)
                r += 1
            r += 2
        ws.freeze_panes = "D4"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- view

def render(ctx):
    lines, fy, q = ctx.lines, ctx.fy, ctx.q
    per, _ = _quarter_slice(lines, fy, q)
    if per.empty:
        st.warning(f"No filings parsed for {fy_label(fy)} Q{q}.")
        return

    filers = sorted(per["EntityKey"].unique(), key=ctx.label)
    c1, c2 = st.columns([3, 1.2])
    scope = c1.selectbox("Report for", ["Statewide"] + filers, key="cr_scope",
                         format_func=lambda k: "Statewide (all filers)" if k == "Statewide"
                         else ctx.label(k))
    statewide = scope == "Statewide"

    if statewide:
        rows = per
        decimals = 0
        show_counts = c2.toggle("Filer counts", value=True, key="cr_counts",
                                help="Under each amount: how many entities have a "
                                     "non-zero amount in that cell.")
        title = "PED Cash Report · Statewide"
        st.caption(f"Sum of {len(filers)} filers for {fy_label(fy)} Q{q}, one workbook each "
                   "(monthly filers: latest workbook in the quarter). Whole dollars. "
                   + ("Small grey number under each amount: entities with a non-zero "
                      "amount in that cell." if show_counts else ""))
    else:
        # All of this entity's workbooks in the quarter; default to the one
        # _quarter_slice kept, but let the user look at any of them.
        raw = lines[(lines["FiscalYearKey"] == fy) & (lines["PeriodOrder"] == q)
                    & (lines["EntityKey"].astype(str) == scope)]
        files = sorted(raw["source_file"].dropna().unique())
        kept = per.loc[per["EntityKey"] == scope, "source_file"].iloc[0]
        if len(files) > 1:
            pick = c2.selectbox("Workbook", files, index=files.index(kept), key="cr_file")
        else:
            pick = kept
        rows = raw[raw["source_file"] == pick].assign(EntityKey=scope)
        decimals, show_counts = 2, False
        title = f"PED Cash Report · {ctx.label(scope)}"
        st.caption(f"Source: {pick}")

    amt, cnt = _grids(rows)
    end = _period_end(fy, q).strftime("%m/%d/%Y")
    subtitle = f"{fy_label(fy)} Q{q} · period ending {end}"

    st.markdown(CSS, unsafe_allow_html=True)
    for block in BLOCKS:
        st.markdown(_block_html(block, amt, cnt, fy, q, decimals, show_counts),
                    unsafe_allow_html=True)

    labels = {n: _line_label(n, fy, q) for n in range(1, 13)}
    fname = ("Statewide" if statewide else scope) + f"_{fy_label(fy)}_Q{q}_cash_report.xlsx"
    st.download_button(
        "Download as Excel", _xlsx(amt, cnt, labels, title, subtitle, statewide), fname,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="cr_dl")
    if statewide:
        st.caption("Line 12 Grand Total here can differ slightly from the Ending cash tab: "
                   "that tab adds every workbook in the quarter, this one counts each "
                   "entity once.")
