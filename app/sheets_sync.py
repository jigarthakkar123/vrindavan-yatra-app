import csv
import io
import json
import re
from typing import Any, Dict, List, Optional, Tuple

import gspread
import httpx
from google.oauth2.service_account import Credentials

from app.config import (
    GOOGLE_SERVICE_ACCOUNT_JSON,
    GOOGLE_SHEET_GID,
    GOOGLE_SHEET_ID,
)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]


def is_write_enabled() -> bool:
    return bool(GOOGLE_SERVICE_ACCOUNT_JSON)


def _get_gspread_client() -> Optional[gspread.Client]:
    if not GOOGLE_SERVICE_ACCOUNT_JSON:
        return None
    info = json.loads(GOOGLE_SERVICE_ACCOUNT_JSON)
    if isinstance(info.get("private_key"), str):
        info["private_key"] = info["private_key"].replace("\\n", "\n")
    creds = Credentials.from_service_account_info(info, scopes=SCOPES)
    return gspread.authorize(creds)


def _clean_mobile(val: str) -> str:
    val = (val or "").strip()
    if not val:
        return ""
    lower = val.lower()
    if any(k in lower for k in ("no number", "pendin", "usa", "na", "n/a")):
        return ""
    digits = re.sub(r"\D", "", val)
    return digits if len(digits) >= 8 else ""


def fetch_sheet_rows() -> Tuple[List[List[str]], str]:
    """
    Fetches all rows from the Google Sheet.
    Uses gspread if Service Account is configured; otherwise falls back to public CSV export.
    Returns (rows, source_mode).
    """
    if GOOGLE_SERVICE_ACCOUNT_JSON:
        client = _get_gspread_client()
        sh = client.open_by_key(GOOGLE_SHEET_ID)
        ws = sh.get_worksheet(0)
        if GOOGLE_SHEET_GID and GOOGLE_SHEET_GID != "0":
            for w in sh.worksheets():
                if str(w.id) == GOOGLE_SHEET_GID:
                    ws = w
                    break
        return ws.get_all_values(), "google_sheets_api"

    csv_url = (
        f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}"
        f"/export?format=csv&gid={GOOGLE_SHEET_GID}"
    )
    with httpx.Client(follow_redirects=True, timeout=20.0) as client:
        resp = client.get(csv_url)
        resp.raise_for_status()
        text = resp.content.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    return rows, "public_csv"


def parse_sheet_rows(rows: List[List[str]]) -> List[Dict[str, Any]]:
    """
    Parses the Vrindavan wedding guest list sheet, handling paired family/member rows.
    """
    header_idx = None
    for idx, r in enumerate(rows):
        cells = [c.strip().lower() for c in r]
        if len(cells) >= 4 and "family" in cells[1] and "person" in cells[3]:
            header_idx = idx
            break

    if header_idx is None:
        header_idx = 6  # Default Row 7 (0-indexed 6)

    def get_cell(row: List[str], col: int) -> str:
        return row[col].strip() if col < len(row) else ""

    families: List[Dict[str, Any]] = []
    i = header_idx + 1
    while i < len(rows):
        row = rows[i]
        group_no = get_cell(row, 0)
        family_name = get_cell(row, 1).upper()
        person_raw = get_cell(row, 3)

        if not family_name:
            i += 1
            continue

        try:
            person_count = max(1, int(re.sub(r"\D", "", person_raw) or "1"))
        except ValueError:
            person_count = 1

        raw_mobiles = [get_cell(row, 4), get_cell(row, 5), get_cell(row, 6)]
        cleaned_mobiles = [_clean_mobile(m) for m in raw_mobiles]
        display_mobiles = [m for m in raw_mobiles if m]

        sheet_aadhar = get_cell(row, 7)
        coming_by = get_cell(row, 8)
        remarks = get_cell(row, 9)

        # Look ahead at next row for individual member names in cols 4, 5, 6
        member_names: List[Tuple[str, str]] = []
        if i + 1 < len(rows):
            next_row = rows[i + 1]
            next_no = get_cell(next_row, 0)
            next_fam = get_cell(next_row, 1)
            if not next_no and not next_fam:
                for col_offset, sheet_col in enumerate((4, 5, 6)):
                    m_name = get_cell(next_row, sheet_col).upper()
                    if m_name:
                        mob = cleaned_mobiles[col_offset] if col_offset < len(cleaned_mobiles) else ""
                        member_names.append((m_name, mob))
                if member_names:
                    i += 1  # Consume the sub-row

        members: List[Dict[str, Any]] = []
        if member_names:
            for idx_m, (m_name, mob) in enumerate(member_names, start=1):
                members.append(
                    {
                        "member_index": idx_m,
                        "name": m_name,
                        "mobile": mob,
                        "is_placeholder": False,
                    }
                )
            for idx_m in range(len(member_names) + 1, person_count + 1):
                mob = cleaned_mobiles[idx_m - 1] if idx_m - 1 < len(cleaned_mobiles) else ""
                members.append(
                    {
                        "member_index": idx_m,
                        "name": f"{family_name} (Member {idx_m})",
                        "mobile": mob,
                        "is_placeholder": True,
                    }
                )
        else:
            # No individual names row; use family name for member 1
            members.append(
                {
                    "member_index": 1,
                    "name": family_name,
                    "mobile": cleaned_mobiles[0] if cleaned_mobiles else "",
                    "is_placeholder": False,
                }
            )
            for idx_m in range(2, person_count + 1):
                mob = cleaned_mobiles[idx_m - 1] if idx_m - 1 < len(cleaned_mobiles) else ""
                members.append(
                    {
                        "member_index": idx_m,
                        "name": f"{family_name} (Member {idx_m})",
                        "mobile": mob,
                        "is_placeholder": True,
                    }
                )

        families.append(
            {
                "sheet_row": i + 1 if not member_names else i,  # 1-indexed family row
                "group_no": group_no,
                "family_name": family_name,
                "person_count": person_count,
                "mobiles": [m for m in cleaned_mobiles if m] or display_mobiles,
                "sheet_aadhar_received": sheet_aadhar,
                "coming_by": coming_by,
                "remarks": remarks,
                "members": members,
            }
        )
        i += 1

    return families


def update_sheet_aadhaar_status(
    sheet_row: int,
    received_in_family: int,
    total_in_family: int,
    person_count: Optional[int] = None,
    member_names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Updates Column H ('Aadhar Recived'), Column J ('Remarks'), and optionally Column D ('Person') in Google Sheets.
    """
    if not GOOGLE_SERVICE_ACCOUNT_JSON:
        return {
            "synced_to_sheet": False,
            "mode": "read_only",
            "message": "Saved in app database. Add GOOGLE_SERVICE_ACCOUNT_JSON to enable 2-way Google Sheet write.",
        }

    try:
        client = _get_gspread_client()
        sh = client.open_by_key(GOOGLE_SHEET_ID)
        ws = sh.get_worksheet(0)
        if GOOGLE_SHEET_GID and GOOGLE_SHEET_GID != "0":
            for w in sh.worksheets():
                if str(w.id) == GOOGLE_SHEET_GID:
                    ws = w
                    break

        if total_in_family > 0 and received_in_family >= total_in_family:
            status_val = "Yes"
        elif received_in_family > 0:
            status_val = f"Partial ({received_in_family}/{total_in_family})"
        else:
            status_val = "No"

        names_str = ""
        if member_names:
            names_str = " — " + ", ".join(member_names)
        remarks_val = f"Aadhaar: {received_in_family}/{total_in_family}{names_str}"

        updates = [
            {"range": f"H{sheet_row}", "values": [[status_val]]},
            {"range": f"J{sheet_row}", "values": [[remarks_val]]},
        ]
        if person_count is not None:
            updates.append({"range": f"D{sheet_row}", "values": [[person_count]]})
        ws.batch_update(updates)

        return {
            "synced_to_sheet": True,
            "mode": "read_write",
            "sheet_row": sheet_row,
            "status_written": status_val,
        }
    except Exception as exc:
        return {
            "synced_to_sheet": False,
            "mode": "error",
            "message": str(exc),
        }


def sync_verified_list_tab(families: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Creates/updates a second tab 'Aadhaar Verified List' in Google Sheets with all
    uploaded Aadhaar passengers grouped by Family Name.
    """
    if not GOOGLE_SERVICE_ACCOUNT_JSON:
        return {"synced_tab": False, "reason": "read_only"}

    try:
        client = _get_gspread_client()
        sh = client.open_by_key(GOOGLE_SHEET_ID)
        tab_title = "Aadhaar Verified List"
        try:
            ws = sh.worksheet(tab_title)
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(title=tab_title, rows=300, cols=10)

        rows_out = [
            [
                "Group No",
                "Family Name",
                "Member #",
                "Name (As Per Aadhaar)",
                "Aadhaar Last 4",
                "DOB",
                "Gender",
                "Mobile",
                "Coming By",
                "Uploaded At",
            ]
        ]

        for fam in families:
            uploaded_members = [
                m for m in fam.get("members", []) if m.get("aadhaar_status") == "received"
            ]
            if not uploaded_members:
                continue
            fam_mob = (fam.get("mobiles") or [""])[0]
            for idx, m in enumerate(uploaded_members, start=1):
                display_name = (m.get("aadhaar_extracted_name") or m.get("name") or "").strip()
                rows_out.append(
                    [
                        fam.get("group_no") or str(fam.get("sheet_row", "")),
                        fam.get("family_name", "") if idx == 1 else "↳ (same family)",
                        str(idx),
                        display_name,
                        m.get("aadhaar_last4", ""),
                        m.get("aadhaar_dob", ""),
                        m.get("aadhaar_gender", ""),
                        m.get("mobile") or fam_mob,
                        fam.get("coming_by", ""),
                        (m.get("uploaded_at") or "")[:19].replace("T", " "),
                    ]
                )

        ws.clear()
        ws.update(range_name="A1", values=rows_out)
        return {"synced_tab": True, "rows_written": len(rows_out) - 1}
    except Exception as exc:
        return {"synced_tab": False, "error": str(exc)}


def sync_train_tickets_tab(families: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Creates/updates a 'Train Ticket List' tab in Google Sheets with train assignments
    for families marked as Coming By = Train.
    """
    if not GOOGLE_SERVICE_ACCOUNT_JSON:
        return {"synced_tab": False, "reason": "read_only"}

    try:
        client = _get_gspread_client()
        sh = client.open_by_key(GOOGLE_SHEET_ID)
        tab_title = "Train Ticket List"
        try:
            ws = sh.worksheet(tab_title)
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(title=tab_title, rows=300, cols=13)

        rows_out = [
            [
                "Group No",
                "Family Name",
                "Passenger Name",
                "Train No",
                "Train Name",
                "Date",
                "Time",
                "From Station",
                "To Station",
                "Coach",
                "Seat No",
                "Berth",
                "PNR",
                "Return Train",
                "Return Date/Time",
                "Return Coach/Seat/Berth",
            ]
        ]

        for fam in families:
            if "train" not in (fam.get("coming_by") or "").lower():
                continue
            for idx, m in enumerate(fam.get("members", []), start=1):
                tt = m.get("train_ticket") or {}
                if not tt:
                    continue
                display_name = (m.get("aadhaar_extracted_name") or m.get("name") or "").strip()
                ret_train = f"{tt.get('return_train_number', '')} {tt.get('return_train_name', '')}".strip()
                ret_dt = f"{tt.get('return_date', '')} {tt.get('return_time', '')}".strip()
                ret_seat = f"{tt.get('return_coach', '')} / {tt.get('return_seat', '')} ({tt.get('return_berth', '')})".strip(" /()")
                rows_out.append(
                    [
                        fam.get("group_no") or str(fam.get("sheet_row", "")),
                        fam.get("family_name", "") if idx == 1 else "↳ (same family)",
                        display_name,
                        tt.get("train_number", ""),
                        tt.get("train_name", ""),
                        tt.get("travel_date", ""),
                        tt.get("departure_time", ""),
                        tt.get("departure_station", ""),
                        tt.get("arrival_station", ""),
                        tt.get("coach_number", ""),
                        tt.get("seat_number", ""),
                        tt.get("berth_type", ""),
                        tt.get("pnr", ""),
                        ret_train,
                        ret_dt,
                        ret_seat,
                    ]
                )

        ws.clear()
        ws.update(range_name="A1", values=rows_out)
        return {"synced_tab": True, "rows_written": len(rows_out) - 1}
    except Exception as exc:
        return {"synced_tab": False, "error": str(exc)}


def append_family_to_sheet(
    group_no: str,
    family_name: str,
    person_count: int,
    mobiles: List[str],
    coming_by: str,
    remarks: str,
    member_names: List[str],
) -> Dict[str, Any]:
    """
    Appends a brand-new family/individual row (and optional member names sub-row)
    to Sheet 1 of the Google Sheet, returning its 1-indexed sheet_row.
    """
    if not GOOGLE_SERVICE_ACCOUNT_JSON:
        return {"synced_to_sheet": False, "sheet_row": None, "mode": "read_only"}

    try:
        client = _get_gspread_client()
        sh = client.open_by_key(GOOGLE_SHEET_ID)
        ws = sh.get_worksheet(0)
        if GOOGLE_SHEET_GID and GOOGLE_SHEET_GID != "0":
            for w in sh.worksheets():
                if str(w.id) == GOOGLE_SHEET_GID:
                    ws = w
                    break

        all_vals = ws.get_all_values()
        next_row = len(all_vals) + 1
        m1 = mobiles[0] if len(mobiles) > 0 else ""
        m2 = mobiles[1] if len(mobiles) > 1 else ""
        m3 = mobiles[2] if len(mobiles) > 2 else ""

        fam_row = [
            group_no,
            family_name,
            "",
            str(person_count),
            m1,
            m2,
            m3,
            "No",
            coming_by,
            remarks,
        ]
        rows_to_append = [fam_row]
        if member_names:
            sub_row = [
                "",
                "",
                "",
                "",
                member_names[0] if len(member_names) > 0 else "",
                member_names[1] if len(member_names) > 1 else "",
                member_names[2] if len(member_names) > 2 else "",
                "",
                "",
                "",
            ]
            rows_to_append.append(sub_row)

        ws.update(range_name=f"A{next_row}", values=rows_to_append)

        # Add No/Yes dropdown on H{next_row}
        sh.batch_update(
            {
                "requests": [
                    {
                        "setDataValidation": {
                            "range": {
                                "sheetId": ws.id,
                                "startRowIndex": next_row - 1,
                                "endRowIndex": next_row,
                                "startColumnIndex": 7,
                                "endColumnIndex": 8,
                            },
                            "rule": {
                                "condition": {
                                    "type": "ONE_OF_LIST",
                                    "values": [
                                        {"userEnteredValue": "No"},
                                        {"userEnteredValue": "Yes"},
                                    ],
                                },
                                "showCustomUi": True,
                                "strict": False,
                            },
                        }
                    }
                ]
            }
        )
        return {"synced_to_sheet": True, "sheet_row": next_row}
    except Exception as exc:
        return {"synced_to_sheet": False, "sheet_row": None, "error": str(exc)}


def update_sheet_travel_mode(sheet_row: int, coming_by: str) -> Dict[str, Any]:
    """
    Updates Column I ('Coming By') in Sheet 1 of the Google Sheet.
    """
    if not GOOGLE_SERVICE_ACCOUNT_JSON:
        return {"synced_to_sheet": False, "mode": "read_only"}
    try:
        client = _get_gspread_client()
        sh = client.open_by_key(GOOGLE_SHEET_ID)
        ws = sh.get_worksheet(0)
        if GOOGLE_SHEET_GID and GOOGLE_SHEET_GID != "0":
            for w in sh.worksheets():
                if str(w.id) == GOOGLE_SHEET_GID:
                    ws = w
                    break
        ws.update(range_name=f"I{sheet_row}", values=[[coming_by]])
        return {"synced_to_sheet": True, "sheet_row": sheet_row, "coming_by": coming_by}
    except Exception as exc:
        return {"synced_to_sheet": False, "error": str(exc)}
