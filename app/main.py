import csv
import io
import mimetypes
import re
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.aadhaar_ocr import extract_aadhaar_details, match_guest
from app.config import (
    BASE_DIR,
    EVENT_DATE,
    EVENT_TITLE,
    GEMINI_API_KEY,
    GOOGLE_SHEET_ID,
)
from app.database import (
    add_guest_to_family,
    get_aadhaar_file_by_guest,
    get_all_families_with_guests,
    get_all_guests_flat,
    get_all_uploaded_files,
    get_conn,
    get_stats,
    init_db,
    log_sync,
    remove_guest_from_family,
    save_aadhaar_for_guest,
    upsert_sheet_data,
)
from app.sheets_sync import (
    fetch_sheet_rows,
    is_write_enabled,
    parse_sheet_rows,
    sync_verified_list_tab,
    update_sheet_aadhaar_status,
)


def _sync_from_sheet_internal() -> Dict[str, Any]:
    rows, source_mode = fetch_sheet_rows()
    parsed = parse_sheet_rows(rows)
    counts = upsert_sheet_data(parsed)
    log_sync(
        "pull_from_sheet",
        "success",
        f"Synced {counts['families']} groups, {counts['guests']} guests via {source_mode}",
    )
    return {"source": source_mode, **counts}


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    stats = get_stats()
    if stats["total_groups"] == 0:
        try:
            _sync_from_sheet_internal()
        except Exception as exc:
            log_sync("initial_pull", "error", str(exc))
    yield


app = FastAPI(title="Vrindavan Yatra — Guest & Aadhaar Manager", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ConfirmUploadRequest(BaseModel):
    pending_file_id: int
    guest_id: int
    extracted: Optional[Dict[str, Any]] = None


class AddGuestRequest(BaseModel):
    name: str
    mobile: str = ""


def _sync_family_and_verified_tab(family_id: int, sheet_row: int, received: int, total: int, person_count: Optional[int] = None) -> Dict[str, Any]:
    families = get_all_families_with_guests()
    fam = next((f for f in families if f["id"] == family_id), None)
    member_names = []
    if fam:
        for m in fam["members"]:
            if m["aadhaar_status"] == "received":
                member_names.append((m.get("aadhaar_extracted_name") or m["name"]).strip())
    sheet_res = update_sheet_aadhaar_status(
        sheet_row,
        received,
        total,
        person_count=person_count,
        member_names=member_names,
    )
    tab_res = sync_verified_list_tab(families)
    sheet_res["verified_tab"] = tab_res
    return sheet_res


@app.post("/api/families/{family_id}/guests")
def api_add_guest(family_id: int, req: AddGuestRequest):
    try:
        res = add_guest_to_family(family_id, req.name, req.mobile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    sheet_res = _sync_family_and_verified_tab(
        family_id,
        res["sheet_row"],
        res["received_in_family"],
        res["total_in_family"],
        person_count=res["new_person_count"],
    )
    return {"ok": True, "added": res, "sheet_sync": sheet_res, "stats": get_stats()}


@app.delete("/api/guests/{guest_id}")
def api_remove_guest(guest_id: int):
    try:
        res = remove_guest_from_family(guest_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    sheet_res = _sync_family_and_verified_tab(
        res["family_id"],
        res["sheet_row"],
        res["received_in_family"],
        res["total_in_family"],
        person_count=res["new_person_count"],
    )
    return {"ok": True, "removed": res, "sheet_sync": sheet_res, "stats": get_stats()}


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "event_title": EVENT_TITLE,
        "event_date": EVENT_DATE,
        "sheet_id": GOOGLE_SHEET_ID,
        "write_enabled": is_write_enabled(),
        "ocr_enabled": bool(GEMINI_API_KEY),
    }


@app.post("/api/sync")
def sync_sheet():
    try:
        res = _sync_from_sheet_internal()
        return {"ok": True, **res, "stats": get_stats()}
    except Exception as exc:
        log_sync("pull_from_sheet", "error", str(exc))
        raise HTTPException(status_code=500, detail=f"Sheet sync failed: {exc}")


@app.get("/api/dashboard")
def dashboard():
    return {
        "event_title": EVENT_TITLE,
        "event_date": EVENT_DATE,
        "sheet_url": f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}/edit",
        "write_enabled": is_write_enabled(),
        "ocr_enabled": bool(GEMINI_API_KEY),
        "stats": get_stats(),
        "families": get_all_families_with_guests(),
    }


@app.get("/api/guests/search")
def search_guests(q: str = Query("", max_length=120)):
    query = q.strip().lower()
    guests = get_all_guests_flat()
    if not query:
        return {"results": guests[:15]}

    scored = []
    for g in guests:
        haystack = " ".join(
            [
                g["name"],
                g["family_name"],
                g.get("mobile", ""),
                " ".join(g.get("family_mobiles", [])),
                g.get("aadhaar_last4", ""),
                g.get("aadhaar_extracted_name", ""),
            ]
        ).lower()
        if query in haystack:
            # Prioritize name prefix / exact substring
            rank = 0
            if g["name"].lower().startswith(query):
                rank = 3
            elif query in g["name"].lower():
                rank = 2
            else:
                rank = 1
            scored.append((rank, g))

    scored.sort(key=lambda x: x[0], reverse=True)
    return {"results": [item[1] for item in scored[:15]]}


@app.post("/api/aadhaar/upload")
async def upload_aadhaar(
    file: UploadFile = File(...),
    guest_id: Optional[int] = Form(None),
    auto_confirm: bool = Form(True),
):
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Empty file uploaded")

    filename = file.filename or "aadhaar_upload"
    content_type = file.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"

    # Extract details via Gemini Vision (or filename fallback)
    extracted = extract_aadhaar_details(file_bytes, content_type, filename)

    # Case 1: Explicit guest_id provided
    if guest_id is not None:
        saved = save_aadhaar_for_guest(guest_id, filename, content_type, file_bytes, extracted)
        sheet_res = _sync_family_and_verified_tab(
            saved["family_id"],
            saved["sheet_row"],
            saved["received_in_family"],
            saved["total_in_family"],
        )
        return {
            "saved": True,
            "needs_confirmation": False,
            "extracted": extracted,
            "saved_info": saved,
            "sheet_sync": sheet_res,
            "stats": get_stats(),
        }

    # Case 2: Auto-match against sheet guests
    guests = get_all_guests_flat()
    match_res = match_guest(extracted, guests)
    best = match_res["best_match"]

    if auto_confirm and match_res["auto_matched"] and best is not None:
        saved = save_aadhaar_for_guest(
            best["guest_id"], filename, content_type, file_bytes, extracted
        )
        sheet_res = _sync_family_and_verified_tab(
            saved["family_id"],
            saved["sheet_row"],
            saved["received_in_family"],
            saved["total_in_family"],
        )
        return {
            "saved": True,
            "needs_confirmation": False,
            "extracted": extracted,
            "match": match_res,
            "saved_info": saved,
            "sheet_sync": sheet_res,
            "stats": get_stats(),
        }

    # Case 3: Needs human confirmation — store unlinked file temporarily in aadhaar_files
    with get_conn() as conn:
        from datetime import datetime, timezone

        cur = conn.execute(
            """
            INSERT INTO aadhaar_files (original_filename, content_type, file_size, file_data, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (filename, content_type, len(file_bytes), file_bytes, datetime.now(timezone.utc).isoformat()),
        )
        pending_file_id = cur.lastrowid

    return {
        "saved": False,
        "needs_confirmation": True,
        "pending_file_id": pending_file_id,
        "filename": filename,
        "extracted": extracted,
        "match": match_res,
    }


@app.post("/api/aadhaar/confirm")
def confirm_aadhaar(req: ConfirmUploadRequest):
    with get_conn() as conn:
        f_row = conn.execute(
            "SELECT * FROM aadhaar_files WHERE id = ?", (req.pending_file_id,)
        ).fetchone()
        if not f_row:
            raise HTTPException(status_code=404, detail="Pending file not found")
        guest = conn.execute("SELECT * FROM guests WHERE id = ?", (req.guest_id,)).fetchone()
        if not guest:
            raise HTTPException(status_code=404, detail="Guest not found")

        extracted = req.extracted or {}
        extracted_name = (extracted.get("full_name") or "").strip()
        new_name = guest["name"]
        new_placeholder = guest["is_placeholder"]
        if guest["is_placeholder"] and extracted_name:
            new_name = extracted_name
            new_placeholder = 0

        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            UPDATE guests
            SET name = ?,
                is_placeholder = ?,
                aadhaar_status = 'received',
                aadhaar_last4 = ?,
                aadhaar_extracted_name = ?,
                aadhaar_dob = ?,
                aadhaar_gender = ?,
                aadhaar_file_id = ?,
                uploaded_at = ?
            WHERE id = ?
            """,
            (
                new_name,
                new_placeholder,
                (extracted.get("aadhaar_last4") or "")[:4],
                extracted_name,
                extracted.get("dob") or "",
                extracted.get("gender") or "",
                req.pending_file_id,
                now,
                req.guest_id,
            ),
        )
        fam_id = guest["family_id"]
        conn.execute(
            "UPDATE families SET sheet_aadhar_received = 'Yes', updated_at = ? WHERE id = ?",
            (now, fam_id),
        )
        fam = conn.execute("SELECT * FROM families WHERE id = ?", (fam_id,)).fetchone()
        members = conn.execute("SELECT * FROM guests WHERE family_id = ?", (fam_id,)).fetchall()

    received_in_fam = sum(
        1 for m in members if m["aadhaar_status"] in ("received", "sheet_only")
    )
    sheet_res = _sync_family_and_verified_tab(
        fam_id, fam["sheet_row"], received_in_fam, len(members)
    )

    return {
        "saved": True,
        "saved_info": {
            "guest_id": req.guest_id,
            "guest_name": new_name,
            "family_id": fam_id,
            "family_name": fam["family_name"],
            "sheet_row": fam["sheet_row"],
        },
        "sheet_sync": sheet_res,
        "stats": get_stats(),
    }


@app.get("/api/aadhaar/download/{guest_id}")
def download_aadhaar(guest_id: int):
    row = get_aadhaar_file_by_guest(guest_id)
    if not row:
        raise HTTPException(status_code=404, detail="No Aadhaar file uploaded for this guest")

    safe_guest = re.sub(r"[^A-Za-z0-9_-]+", "_", row["guest_name"]).strip("_") or "guest"
    ext = Path(row["original_filename"]).suffix or ".bin"
    download_name = f"{safe_guest}_Aadhaar{ext}"

    return Response(
        content=row["file_data"],
        media_type=row["content_type"] or "application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{download_name}"'},
    )


@app.get("/api/aadhaar/download-all-zip")
def download_all_zip():
    files = get_all_uploaded_files()
    if not files:
        raise HTTPException(status_code=404, detail="No Aadhaar files uploaded yet")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        used_names = set()
        for f in files:
            fam_clean = re.sub(r"[^A-Za-z0-9_-]+", "_", f["family_name"]).strip("_")
            guest_clean = re.sub(r"[^A-Za-z0-9_-]+", "_", f["guest_name"]).strip("_")
            ext = Path(f["original_filename"]).suffix or ".bin"
            arcname = f"{fam_clean}/{guest_clean}_Aadhaar{ext}"
            if arcname in used_names:
                arcname = f"{fam_clean}/{guest_clean}_{f['id']}_Aadhaar{ext}"
            used_names.add(arcname)
            zf.writestr(arcname, f["file_data"])
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="Vrindavan_Yatra_Aadhaar_Cards.zip"'},
    )


def _build_report_rows(kind: str):
    guests = get_all_guests_flat()
    if kind == "received":
        filtered = [g for g in guests if g["aadhaar_status"] in ("received", "sheet_only")]
    else:
        filtered = [g for g in guests if g["aadhaar_status"] == "pending"]
    return filtered


@app.get("/api/reports/{kind}")
def get_report(kind: str, format: str = Query("json")):
    if kind not in ("received", "pending"):
        raise HTTPException(status_code=400, detail="Report kind must be 'received' or 'pending'")

    items = _build_report_rows(kind)

    if format == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "Group No",
                "Family Name",
                "Guest Name",
                "Mobile",
                "Coming By",
                "Aadhaar Status",
                "Aadhaar Last 4",
                "File Uploaded",
            ]
        )
        for g in items:
            mob = g["mobile"] or (g["family_mobiles"][0] if g.get("family_mobiles") else "")
            writer.writerow(
                [
                    g["group_no"],
                    g["family_name"],
                    g["name"],
                    mob,
                    g["coming_by"],
                    g["aadhaar_status"],
                    g["aadhaar_last4"],
                    "Yes" if g["has_file"] else "No",
                ]
            )
        out.seek(0)
        fname = f"vrindavan_aadhaar_{kind}_report.csv"
        return Response(
            content=out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )

    return {
        "kind": kind,
        "count": len(items),
        "stats": get_stats(),
        "items": items,
    }


static_dir = BASE_DIR / "static"
static_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/")
def serve_index():
    return FileResponse(str(static_dir / "index.html"))
