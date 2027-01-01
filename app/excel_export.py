import io
from typing import Any, Dict, List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side


def build_booking_groups_xlsx(
    rows: List[Dict[str, Any]],
    group_mobiles_map: Dict[str, List[str]],
) -> bytes:
    """
    Creates an agent-ready Excel (.xlsx) workbook with:
      1. 'Agent Booking Sheet': Clean 6-person grouped blocks (Sr No 1-6, Name, Age, Gender, Main Mobile)
      2. 'All Passengers (Flat)': Flat table for easy filtering/copying
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Agent Booking Sheet"

    thin = Side(border_style="thin", color="CCCCCC")
    border_all = Border(left=thin, right=thin, top=thin, bottom=thin)

    title_font = Font(name="Calibri", size=13, bold=True, color="1E293B")
    sub_font = Font(name="Calibri", size=10, italic=True, color="475569")
    grp_sr_fill = PatternFill("solid", fgColor="FEF3C7")
    grp_early_fill = PatternFill("solid", fgColor="DCFCE7")
    grp_gen_fill = PatternFill("solid", fgColor="E0E7FF")
    grp_font = Font(name="Calibri", size=11, bold=True, color="1E293B")
    tbl_hdr_fill = PatternFill("solid", fgColor="233056")
    tbl_hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    cell_font = Font(name="Calibri", size=10)
    bold_font = Font(name="Calibri", size=10, bold=True)

    # Title
    ws.merge_cells("A1:E1")
    ws["A1"] = "Jay Swaminarayan — Vrindavan Yatra (8th March 2027) | IRCTC Ticket Booking Sheet"
    ws["A1"].font = title_font
    ws.merge_cells("A2:E2")
    ws["A2"] = "6 Passengers Per Group • 1 Main Mobile Number Per Group (for OTP / Cancellation)"
    ws["A2"].font = sub_font

    # Group rows in order
    grouped_order: List[str] = []
    by_group: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        bg = r["booking_group"]
        if bg not in by_group:
            grouped_order.append(bg)
            by_group[bg] = []
        by_group[bg].append(r)

    cur_row = 4
    for bg in grouped_order:
        members = by_group[bg]
        main_mob = (group_mobiles_map.get(bg) or [""])[0]
        if not main_mob and members:
            main_mob = members[0].get("mobile", "") or ""

        # Group Banner Row
        ws.merge_cells(start_row=cur_row, start_column=1, end_row=cur_row, end_column=5)
        banner_text = f"GROUP: {bg}  ({len(members)}/6 Passengers)"
        if main_mob:
            banner_text += f"   |   Main Mobile (OTP): {main_mob}"
        c = ws.cell(row=cur_row, column=1, value=banner_text)
        c.font = grp_font
        fill = grp_sr_fill if bg.startswith("SR-") else grp_early_fill if bg.startswith("EARLY-") else grp_gen_fill
        for col_i in range(1, 6):
            cell = ws.cell(row=cur_row, column=col_i)
            cell.fill = fill
            cell.border = border_all
        cur_row += 1

        # Column Headers (Sr No 1-6, Name, Age, Gender, Mobile Number Main)
        headers = ["Sr No", "Passenger Name", "Age", "Gender", "Mobile Number (Main)"]
        for col_i, h in enumerate(headers, start=1):
            hc = ws.cell(row=cur_row, column=col_i, value=h)
            hc.font = tbl_hdr_font
            hc.fill = tbl_hdr_fill
            hc.border = border_all
            hc.alignment = Alignment(horizontal="center" if col_i in (1, 3, 4) else "left", vertical="center")
        cur_row += 1

        # Member Rows (1..6)
        for idx, m in enumerate(members, start=1):
            mob_val = main_mob if idx == 1 else ""
            vals = [idx, m["guest_name"], m["age"] if m["age"] != "" else "", m["gender"], mob_val]
            for col_i, val in enumerate(vals, start=1):
                mc = ws.cell(row=cur_row, column=col_i, value=val)
                mc.font = bold_font if col_i in (2, 5) and val else cell_font
                mc.border = border_all
                mc.alignment = Alignment(horizontal="center" if col_i in (1, 3, 4) else "left", vertical="center")
            cur_row += 1

        cur_row += 1  # Blank separator row between groups

    # Column widths for Sheet 1
    ws.column_dimensions["A"].width = 8
    ws.column_dimensions["B"].width = 34
    ws.column_dimensions["C"].width = 8
    ws.column_dimensions["D"].width = 11
    ws.column_dimensions["E"].width = 22
    ws.page_setup.orientation = ws.ORIENTATION_PORTRAIT
    ws.page_setup.paperSize = ws.PAPERSIZE_A4

    # Sheet 2: Flat Table
    ws2 = wb.create_sheet("All Passengers (Flat)")
    flat_headers = ["Booking Group", "Sr No", "Passenger Name", "Age", "Gender", "Mobile Number (Main)"]
    for col_i, h in enumerate(flat_headers, start=1):
        hc = ws2.cell(row=1, column=col_i, value=h)
        hc.font = tbl_hdr_font
        hc.fill = tbl_hdr_fill
        hc.border = border_all

    r_idx = 2
    for bg in grouped_order:
        members = by_group[bg]
        main_mob = (group_mobiles_map.get(bg) or [""])[0]
        for idx, m in enumerate(members, start=1):
            vals = [bg, idx, m["guest_name"], m["age"] if m["age"] != "" else "", m["gender"], main_mob if idx == 1 else ""]
            for col_i, val in enumerate(vals, start=1):
                mc = ws2.cell(row=r_idx, column=col_i, value=val)
                mc.font = cell_font
                mc.border = border_all
            r_idx += 1

    ws2.column_dimensions["A"].width = 16
    ws2.column_dimensions["B"].width = 8
    ws2.column_dimensions["C"].width = 34
    ws2.column_dimensions["D"].width = 8
    ws2.column_dimensions["E"].width = 11
    ws2.column_dimensions["F"].width = 22

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def build_sheet_sequence_xlsx(items: List[Dict[str, Any]]) -> bytes:
    """
    Exports guests in exact Google Sheet sequence:
    Sr. No. | Sheet No. | Family Name | Full Name (As Per Aadhaar) | Age | Gender | Mobile Number
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Final Booking List"

    thin = Side(border_style="thin", color="CCCCCC")
    border_all = Border(left=thin, right=thin, top=thin, bottom=thin)
    hdr_fill = PatternFill("solid", fgColor="233056")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    title_font = Font(name="Calibri", size=13, bold=True, color="1E293B")
    bold_font = Font(name="Calibri", size=10, bold=True)
    cell_font = Font(name="Calibri", size=10)
    alt_fill = PatternFill("solid", fgColor="F8FAFC")
    white_fill = PatternFill("solid", fgColor="FFFFFF")

    ws.merge_cells("A1:G1")
    ws["A1"] = f"Jay Swaminarayan — Vrindavan Yatra (8th March 2027) | Final Aadhaar List ({len(items)} Passengers)"
    ws["A1"].font = title_font

    headers = ["Sr. No.", "Sheet No.", "Family Name", "Full Name (As Per Aadhaar)", "Age", "Gender", "Mobile Number"]
    for c_i, h in enumerate(headers, 1):
        cell = ws.cell(row=3, column=c_i, value=h)
        cell.font = hdr_font
        cell.fill = hdr_fill
        cell.border = border_all
        cell.alignment = Alignment(horizontal="center" if c_i in (1, 2, 5, 6) else "left", vertical="center")

    fam_toggle = False
    last_fam = None
    for idx, r in enumerate(items, 1):
        fam_name = (r.get("family_name") or "").strip().upper()
        if fam_name != last_fam:
            last_fam = fam_name
            fam_toggle = not fam_toggle
        row_fill = alt_fill if fam_toggle else white_fill
        vals = [
            idx,
            r.get("group_no") or str(r.get("sheet_row", "")),
            fam_name,
            (r.get("aadhaar_extracted_name") or r.get("name") or "").strip().upper(),
            r.get("age", ""),
            (r.get("aadhaar_gender") or "").strip().title(),
            r.get("display_mobile") or "",
        ]
        for c_i, v in enumerate(vals, 1):
            cell = ws.cell(row=3 + idx, column=c_i, value=v)
            cell.font = bold_font if c_i == 4 else cell_font
            cell.fill = row_fill
            cell.border = border_all
            cell.alignment = Alignment(horizontal="center" if c_i in (1, 2, 5, 6) else "left", vertical="center")

    for col, w in zip("ABCDEFG", [8, 10, 32, 34, 7, 10, 16]):
        ws.column_dimensions[col].width = w

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()
