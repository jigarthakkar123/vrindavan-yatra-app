import csv
import io
import math
import mimetypes
import re
import zipfile
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.aadhaar_ocr import extract_aadhaar_details, match_guest
from app.excel_export import build_booking_groups_xlsx, build_sheet_sequence_xlsx
from app.pdf_sheet import build_aadhaar_8_per_a4_pdf
from app.config import (
    BASE_DIR,
    DATA_DIR,
    EVENT_DATE,
    EVENT_TITLE,
    GEMINI_API_KEY,
    GOOGLE_SHEET_ID,
    ONLY_TRAIN_GUESTS,
)
from app.database import (
    add_guest_to_family,
    assign_booking_group,
    bulk_assign_booking_groups,
    clear_guest_aadhaar,
    confirm_pending_file,
    create_new_family,
    find_duplicate_aadhaar,
    get_aadhaar_file_by_guest,
    get_all_families_with_guests,
    get_all_guests_flat,
    get_all_uploaded_files,
    get_file_bytes_by_id,
    get_missing_ocr_guests,
    get_stats,
    get_uploaded_files_metadata,
    init_db,
    log_sync,
    open_file_fetcher,
    remove_guest_from_family,
    save_aadhaar_for_guest,
    save_pending_file,
    save_train_ticket,
    update_family_travel_mode,
    update_guest_ocr_fields,
    upsert_sheet_data,
)
from app.sheets_sync import (
    append_family_to_sheet,
    fetch_sheet_rows,
    is_write_enabled,
    parse_sheet_rows,
    sync_train_tickets_tab,
    sync_verified_list_tab,
    update_sheet_aadhaar_status,
    update_sheet_travel_mode,
)


def _sync_from_sheet_internal() -> Dict[str, Any]:
    rows, source_mode = fetch_sheet_rows()
    parsed = parse_sheet_rows(rows)
    if ONLY_TRAIN_GUESTS:
        parsed = [f for f in parsed if "train" in (f.get("coming_by") or "").lower()]
    counts = upsert_sheet_data(parsed)
    log_sync(
        "pull_from_sheet",
        "success",
        f"Synced {counts['families']} Train groups, {counts['guests']} guests via {source_mode}",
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


class CreateFamilyRequest(BaseModel):
    family_name: str
    person_count: int = 1
    mobiles: str = ""
    coming_by: str = ""
    member_names: str = ""
    remarks: str = ""


@app.post("/api/families")
def api_create_family(req: CreateFamilyRequest):
    mob_list = [m.strip() for m in req.mobiles.split(",") if m.strip()]
    mem_list = [m.strip() for m in req.member_names.split(",") if m.strip()]
    p_count = max(1, req.person_count, len(mem_list))
    group_no = str(get_stats()["total_groups"] + 1)

    sheet_res = append_family_to_sheet(
        group_no=group_no,
        family_name=req.family_name.strip(),
        person_count=p_count,
        mobiles=mob_list,
        coming_by=req.coming_by.strip(),
        remarks=req.remarks.strip(),
        member_names=mem_list,
    )
    try:
        created = create_new_family(
            family_name=req.family_name,
            person_count=p_count,
            mobiles=mob_list,
            coming_by=req.coming_by,
            remarks=req.remarks,
            member_names=mem_list,
            sheet_row=sheet_res.get("sheet_row"),
            group_no=group_no,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {"ok": True, "family": created, "sheet_sync": sheet_res, "stats": get_stats()}


class TrainTicketRequest(BaseModel):
    train_number: str = ""
    train_name: str = ""
    travel_date: str = ""
    departure_time: str = ""
    departure_station: str = ""
    arrival_station: str = ""
    coach_number: str = ""
    seat_number: str = ""
    berth_type: str = ""
    pnr: str = ""
    return_train_number: str = ""
    return_train_name: str = ""
    return_date: str = ""
    return_time: str = ""
    return_from: str = ""
    return_to: str = ""
    return_coach: str = ""
    return_seat: str = ""
    return_berth: str = ""
    return_pnr: str = ""
    apply_common_to_family: bool = False


class TravelModeRequest(BaseModel):
    coming_by: str = ""


@app.put("/api/families/{family_id}/travel-mode")
def api_update_travel_mode(family_id: int, req: TravelModeRequest):
    try:
        res = update_family_travel_mode(family_id, req.coming_by)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    sheet_res = update_sheet_travel_mode(res["sheet_row"], res["coming_by"])
    return {"ok": True, "updated": res, "sheet_sync": sheet_res}


@app.put("/api/guests/{guest_id}/train")
def api_save_train(guest_id: int, req: TrainTicketRequest):
    try:
        res = save_train_ticket(
            guest_id,
            req.model_dump(exclude={"apply_common_to_family"}),
            apply_common_to_family=req.apply_common_to_family,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    tab_res = sync_train_tickets_tab(get_all_families_with_guests())
    return {"ok": True, "train_saved": res, "train_tab_sync": tab_res}


@app.get("/api/reports/train")
def get_train_report(format: str = Query("json")):
    families = get_all_families_with_guests()
    train_rows = []
    for fam in families:
        if "train" not in (fam.get("coming_by") or "").lower():
            continue
        for m in fam.get("members", []):
            tt = m.get("train_ticket") or {}
            train_rows.append(
                {
                    "group_no": fam.get("group_no") or str(fam.get("sheet_row", "")),
                    "family_name": fam.get("family_name", ""),
                    "guest_id": m["id"],
                    "guest_name": m.get("aadhaar_extracted_name") or m["name"],
                    "mobile": m.get("mobile") or ((fam.get("mobiles") or [""])[0]),
                    "train_number": tt.get("train_number", ""),
                    "train_name": tt.get("train_name", ""),
                    "travel_date": tt.get("travel_date", ""),
                    "departure_time": tt.get("departure_time", ""),
                    "departure_station": tt.get("departure_station", ""),
                    "arrival_station": tt.get("arrival_station", ""),
                    "coach_number": tt.get("coach_number", ""),
                    "seat_number": tt.get("seat_number", ""),
                    "berth_type": tt.get("berth_type", ""),
                    "pnr": tt.get("pnr", ""),
                }
            )

    if format == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "Group No",
                "Family Name",
                "Passenger Name",
                "Mobile",
                "Train No",
                "Train Name",
                "Date",
                "Time",
                "Departure Station",
                "Arrival Station",
                "Coach",
                "Seat No",
                "Berth",
                "PNR",
            ]
        )
        for r in train_rows:
            writer.writerow(
                [
                    r["group_no"],
                    r["family_name"],
                    r["guest_name"],
                    r["mobile"],
                    r["train_number"],
                    r["train_name"],
                    r["travel_date"],
                    r["departure_time"],
                    r["departure_station"],
                    r["arrival_station"],
                    r["coach_number"],
                    r["seat_number"],
                    r["berth_type"],
                    r["pnr"],
                ]
            )
        out.seek(0)
        return Response(
            content=out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="vrindavan_train_chart.csv"'},
        )

    return {"count": len(train_rows), "items": train_rows}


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
    families = get_all_families_with_guests()
    sr_count = 0
    gen_count = 0
    group_counts: Dict[str, int] = {}

    for fam in families:
        for m in fam["members"]:
            age = _compute_age(m.get("aadhaar_dob", ""))
            senior = _is_senior(age, m.get("aadhaar_gender", ""))
            m["age"] = age
            m["is_senior"] = senior
            if senior:
                sr_count += 1
            else:
                gen_count += 1
            bg = (m.get("booking_group") or "").strip().upper()
            if bg:
                group_counts[bg] = group_counts.get(bg, 0) + 1

    # Compute available SR-1..N and GEN-1..M slots (at least enough for total people, plus any existing)
    sr_slots = max(1, math.ceil(sr_count / 6))
    gen_slots = max(1, math.ceil(gen_count / 6))
    early_slots = 2
    for bg in group_counts:
        if bg.startswith("SR-"):
            try:
                sr_slots = max(sr_slots, int(bg.split("-")[1]))
            except (IndexError, ValueError):
                pass
        elif bg.startswith("GEN-"):
            try:
                gen_slots = max(gen_slots, int(bg.split("-")[1]))
            except (IndexError, ValueError):
                pass
        elif bg.startswith("EARLY-"):
            try:
                early_slots = max(early_slots, int(bg.split("-")[1]))
            except (IndexError, ValueError):
                pass

    booking_groups = []
    for i in range(1, early_slots + 1):
        name = f"EARLY-{i}"
        booking_groups.append({"name": name, "kind": "early", "count": group_counts.get(name, 0), "max": 6})
    for i in range(1, sr_slots + 1):
        name = f"SR-{i}"
        booking_groups.append({"name": name, "kind": "senior", "count": group_counts.get(name, 0), "max": 6})
    for i in range(1, gen_slots + 1):
        name = f"GEN-{i}"
        booking_groups.append({"name": name, "kind": "general", "count": group_counts.get(name, 0), "max": 6})

    return {
        "event_title": EVENT_TITLE,
        "event_date": EVENT_DATE,
        "sheet_url": f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}/edit",
        "write_enabled": is_write_enabled(),
        "ocr_enabled": bool(GEMINI_API_KEY),
        "stats": get_stats(),
        "families": families,
        "booking_groups": booking_groups,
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
    force_duplicate: bool = Form(False),
):
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Empty file uploaded")

    filename = file.filename or "aadhaar_upload"
    content_type = file.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"

    # Extract details via Gemini Vision (or filename fallback)
    extracted = extract_aadhaar_details(file_bytes, content_type, filename)

    dup = None
    if not force_duplicate:
        dup = find_duplicate_aadhaar(
            extracted.get("aadhaar_last4", ""),
            extracted.get("full_name", ""),
            exclude_guest_id=guest_id,
        )

    if dup:
        pending_file_id = save_pending_file(filename, content_type, file_bytes)
        guests = get_all_guests_flat()
        match_res = match_guest(extracted, guests)
        if guest_id is not None:
            target = next((g for g in guests if g["id"] == guest_id), None)
            if target:
                match_res["candidates"] = [
                    {
                        "guest_id": target["id"],
                        "guest_name": target["name"],
                        "family_id": target["family_id"],
                        "family_name": target["family_name"],
                        "score": 100,
                    }
                ] + [c for c in match_res["candidates"] if c["guest_id"] != guest_id][:4]
        return {
            "saved": False,
            "needs_confirmation": True,
            "duplicate_warning": f"Duplicate Aadhaar detected! Already uploaded for {dup.get('aadhaar_extracted_name') or dup['name']} ({dup['family_name']}, XXXX-{dup['aadhaar_last4']}).",
            "pending_file_id": pending_file_id,
            "filename": filename,
            "extracted": extracted,
            "match": match_res,
        }

    # Case 1: Explicit guest_id provided
    if guest_id is not None:
        try:
            saved = save_aadhaar_for_guest(guest_id, filename, content_type, file_bytes, extracted)
        except ValueError as exc:
            raise HTTPException(
                status_code=404,
                detail=f"{exc}. The guest list was recently synced — please refresh and try again.",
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
    pending_file_id = save_pending_file(filename, content_type, file_bytes)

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
    try:
        saved = confirm_pending_file(req.pending_file_id, req.guest_id, req.extracted)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    sheet_res = _sync_family_and_verified_tab(
        saved["family_id"],
        saved["sheet_row"],
        saved["received_in_family"],
        saved["total_in_family"],
    )

    return {
        "saved": True,
        "saved_info": {
            "guest_id": saved["guest_id"],
            "guest_name": saved["guest_name"],
            "family_id": saved["family_id"],
            "family_name": saved["family_name"],
            "sheet_row": saved["sheet_row"],
        },
        "sheet_sync": sheet_res,
        "stats": get_stats(),
    }


@app.delete("/api/aadhaar/{guest_id}")
def api_clear_aadhaar(guest_id: int):
    try:
        res = clear_guest_aadhaar(guest_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    sheet_res = _sync_family_and_verified_tab(
        res["family_id"],
        res["sheet_row"],
        res["received_in_family"],
        res["total_in_family"],
    )
    return {"ok": True, "cleared": res, "sheet_sync": sheet_res, "stats": get_stats()}


@app.post("/api/aadhaar/rescan-missing")
def api_rescan_missing_ocr():
    missing = get_missing_ocr_guests()
    updated = 0
    quota_hit = False
    for g in missing:
        res = extract_aadhaar_details(
            g["file_data"], g["content_type"] or "image/jpeg", g["original_filename"]
        )
        if res.get("ocr_used", "").startswith("gemini_vision"):
            if res.get("full_name") or res.get("aadhaar_last4"):
                update_guest_ocr_fields(g["id"], res)
                updated += 1
        elif "429" in str(res.get("note", "")) or "RESOURCE_EXHAUSTED" in str(res.get("note", "")):
            quota_hit = True
            break

    if updated > 0:
        sync_verified_list_tab(get_all_families_with_guests())

    return {
        "ok": True,
        "total_missing": len(missing),
        "updated": updated,
        "remaining": len(missing) - updated,
        "quota_hit": quota_hit,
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


@app.get("/api/aadhaar/print-sheet.pdf")
def print_aadhaar_8_per_a4():
    meta = get_uploaded_files_metadata()
    if not meta:
        raise HTTPException(status_code=404, detail="No Aadhaar files uploaded yet")

    cache_key = f"{len(meta)}_{max(m['file_id'] for m in meta)}"
    cache_pdf = DATA_DIR / f"print_sheet_{cache_key}.pdf"
    if cache_pdf.exists():
        return FileResponse(
            str(cache_pdf),
            media_type="application/pdf",
            headers={"Content-Disposition": 'inline; filename="Vrindavan_Aadhaar_8_Per_A4.pdf"'},
        )

    # Clean up old cached PDFs
    for old in DATA_DIR.glob("print_sheet_*.pdf"):
        try:
            old.unlink()
        except OSError:
            pass

    with open_file_fetcher() as fetch_bytes:
        pdf_bytes = build_aadhaar_8_per_a4_pdf(meta, fetch_bytes=fetch_bytes)

    try:
        cache_pdf.write_bytes(pdf_bytes)
    except OSError:
        pass

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="Vrindavan_Aadhaar_8_Per_A4.pdf"'},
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


def _compute_age(dob_str: str, ref_date: date = date(2027, 3, 8)) -> Optional[int]:
    s = (dob_str or "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d{4}", s):
        return ref_date.year - int(s)
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y"):
        try:
            d = datetime.strptime(s, fmt).date()
            return ref_date.year - d.year - ((ref_date.month, ref_date.day) < (d.month, d.day))
        except ValueError:
            continue
    m = re.search(r"\b(19\d{2}|20\d{2})\b", s)
    if m:
        return ref_date.year - int(m.group(1))
    return None


def _is_senior(age: Optional[int], gender: str) -> bool:
    if age is None:
        return False
    g = (gender or "").strip().lower()
    if g.startswith("f"):
        return age >= 58
    return age >= 60


class BookingGroupRequest(BaseModel):
    booking_group: str = ""


@app.put("/api/guests/{guest_id}/booking-group")
def api_assign_booking_group(guest_id: int, req: BookingGroupRequest):
    try:
        res = assign_booking_group(guest_id, req.booking_group)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, **res}


@app.post("/api/booking-groups/auto-assign")
def api_auto_assign_booking_groups():
    families = get_all_families_with_guests()
    group_counts: Dict[str, int] = {}
    unassigned_sr = []
    unassigned_gen = []

    for fam in families:
        for m in fam["members"]:
            bg = (m.get("booking_group") or "").strip().upper()
            if bg:
                group_counts[bg] = group_counts.get(bg, 0) + 1
            else:
                age = _compute_age(m.get("aadhaar_dob", ""))
                if _is_senior(age, m.get("aadhaar_gender", "")):
                    unassigned_sr.append(m["id"])
                else:
                    unassigned_gen.append(m["id"])

    assignments = []

    def _pack(guest_ids, prefix: str):
        idx = 1
        for gid in guest_ids:
            while group_counts.get(f"{prefix}-{idx}", 0) >= 6:
                idx += 1
            grp = f"{prefix}-{idx}"
            assignments.append((gid, grp))
            group_counts[grp] = group_counts.get(grp, 0) + 1

    _pack(unassigned_sr, "SR")
    _pack(unassigned_gen, "GEN")

    count = bulk_assign_booking_groups(assignments)
    return {"ok": True, "assigned_count": count, "senior_assigned": len(unassigned_sr), "general_assigned": len(unassigned_gen)}


@app.post("/api/booking-groups/reset")
def api_reset_booking_groups():
    from app.database import get_conn, _exec
    with get_conn() as conn:
        _exec(conn, "UPDATE guests SET booking_group = '' WHERE booking_group != ''")
    return {"ok": True}


@app.get("/api/reports/booking-groups")
def get_booking_groups_report(group: str = Query("all"), format: str = Query("json")):
    families = get_all_families_with_guests()
    rows = []
    for fam in families:
        fam_mob = (fam.get("mobiles") or [""])[0]
        for m in fam["members"]:
            age = _compute_age(m.get("aadhaar_dob", ""))
            senior = _is_senior(age, m.get("aadhaar_gender", ""))
            bg = (m.get("booking_group") or "").strip().upper()
            if group == "senior" and not bg.startswith("SR-"):
                continue
            elif group == "general" and not bg.startswith("GEN-"):
                continue
            elif group == "early" and not bg.startswith("EARLY-"):
                continue
            elif group == "unassigned" and bg:
                continue
            elif group not in ("all", "senior", "general", "early", "unassigned") and bg != group.upper():
                continue

            tt = m.get("train_ticket") or {}
            rows.append(
                {
                    "booking_group": bg or "UNASSIGNED",
                    "group_type": "Senior Citizen (60M/58F)" if bg.startswith("SR-") or (not bg and senior) else "General",
                    "is_senior": senior,
                    "guest_id": m["id"],
                    "guest_name": m.get("aadhaar_extracted_name") or m["name"],
                    "age": age if age is not None else "",
                    "dob": m.get("aadhaar_dob", ""),
                    "gender": m.get("aadhaar_gender", ""),
                    "aadhaar_last4": m.get("aadhaar_last4", ""),
                    "mobile": m.get("mobile") or fam_mob,
                    "family_name": fam.get("family_name", ""),
                    "booking_group_at": m.get("booking_group_at") or "",
                    "berth_info": f"{tt.get('coach_number', '')}/{tt.get('seat_number', '')} ({tt.get('berth_type', '')})".strip("/ ()")
                    if tt
                    else "",
                }
            )

    def _sort_key(r):
        bg = r["booking_group"]
        ts = r.get("booking_group_at") or "9999"
        if bg.startswith("SR-"):
            try:
                return (0, int(bg.split("-")[1]), ts, r["guest_name"])
            except ValueError:
                return (0, 999, ts, r["guest_name"])
        if bg.startswith("GEN-"):
            try:
                return (1, int(bg.split("-")[1]), ts, r["guest_name"])
            except ValueError:
                return (1, 999, ts, r["guest_name"])
        if bg.startswith("EARLY-"):
            try:
                return (2, int(bg.split("-")[1]), ts, r["guest_name"])
            except ValueError:
                return (2, 999, ts, r["guest_name"])
        return (3, 999, ts, r["guest_name"])

    rows.sort(key=_sort_key)

    # Apply mobile rule per 6-person group:
    # - Senior (SR-*): up to 3 unique mobile numbers (for cancellation OTP backup)
    # - General (GEN-*): 1 mobile number per 6-person group
    by_group: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by_group.setdefault(r["booking_group"], []).append(r)

    group_mobiles_map: Dict[str, List[str]] = {}
    for bg, members in by_group.items():
        if bg == "UNASSIGNED":
            for m in members:
                m["booking_mobile"] = m["mobile"]
            continue

        max_mobs = 1
        seen_mobs: List[str] = []
        for m in members:
            mob = (m.get("mobile") or "").strip()
            if mob and mob not in seen_mobs:
                seen_mobs.append(mob)
            if len(seen_mobs) >= max_mobs:
                break

        group_mobiles_map[bg] = seen_mobs
        # Show the selected mobile(s) on the first 3 (for SR) or 1st (for GEN) row(s)
        assigned_mobs: List[str] = []
        for m in members:
            mob = (m.get("mobile") or "").strip()
            if mob and mob in seen_mobs and mob not in assigned_mobs:
                m["booking_mobile"] = mob
                assigned_mobs.append(mob)
            else:
                m["booking_mobile"] = ""
        # Fallback if unique mobiles weren't matched on rows
        if not assigned_mobs and seen_mobs:
            members[0]["booking_mobile"] = seen_mobs[0]

    if format == "xlsx":
        xlsx_bytes = build_booking_groups_xlsx(rows, group_mobiles_map)
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="Vrindavan_Ticket_Booking_Agent_Sheet.xlsx"'},
        )

    if format == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "Booking Group",
                "Sr No",
                "Passenger Name",
                "Age",
                "Gender",
                "Mobile",
            ]
        )
        slot_counter: Dict[str, int] = {}
        for r in rows:
            bg = r["booking_group"]
            slot_counter[bg] = slot_counter.get(bg, 0) + 1
            writer.writerow(
                [
                    bg,
                    slot_counter[bg],
                    r["guest_name"],
                    r["age"],
                    r["gender"],
                    r.get("booking_mobile", ""),
                ]
            )
        out.seek(0)
        return Response(
            content=out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="vrindavan_ticket_booking_groups.csv"'},
        )

    return {"count": len(rows), "group_mobiles": group_mobiles_map, "items": rows}


@app.get("/api/reports/seniors")
def get_seniors_report(format: str = Query("json")):
    families = get_all_families_with_guests()
    seniors = []
    for fam in families:
        fam_mob = (fam.get("mobiles") or [""])[0]
        for m in fam.get("members", []):
            age = _compute_age(m.get("aadhaar_dob", ""))
            if _is_senior(age, m.get("aadhaar_gender", "")):
                tt = m.get("train_ticket") or {}
                seniors.append(
                    {
                        "guest_id": m["id"],
                        "guest_name": m.get("aadhaar_extracted_name") or m["name"],
                        "age": age,
                        "dob": m.get("aadhaar_dob", ""),
                        "gender": m.get("aadhaar_gender", ""),
                        "group_no": fam.get("group_no") or str(fam.get("sheet_row", "")),
                        "family_name": fam.get("family_name", ""),
                        "mobile": m.get("mobile") or fam_mob,
                        "coming_by": fam.get("coming_by", ""),
                        "aadhaar_last4": m.get("aadhaar_last4", ""),
                        "berth_info": f"{tt.get('coach_number', '')}/{tt.get('seat_number', '')} ({tt.get('berth_type', '')})".strip("/ ()")
                        if tt
                        else "",
                    }
                )
    seniors.sort(key=lambda x: (x["family_name"].lower(), -x["age"]))

    if format == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "Group No",
                "Family Name",
                "Passenger Name",
                "Age (on 8 Mar 2027)",
                "DOB",
                "Gender",
                "Mobile",
                "Coming By",
                "Coach / Seat / Berth",
            ]
        )
        for s in seniors:
            writer.writerow(
                [
                    s["group_no"],
                    s["family_name"],
                    s["guest_name"],
                    s["age"],
                    s["dob"],
                    s["gender"],
                    s["mobile"],
                    s["coming_by"],
                    s["berth_info"],
                ]
            )
        out.seek(0)
        return Response(
            content=out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="vrindavan_senior_citizens.csv"'},
        )

    return {"criteria": "Male 60+ / Female 58+", "count": len(seniors), "items": seniors}


def _build_report_rows(kind: str):
    guests = get_all_guests_flat()
    if kind == "received":
        filtered = [g for g in guests if g["aadhaar_status"] in ("received", "sheet_only")]
    elif kind == "pending":
        filtered = [g for g in guests if g["aadhaar_status"] == "pending"]
    else:
        filtered = guests
    return filtered


@app.get("/api/reports/{kind}")
def get_report(kind: str, format: str = Query("json")):
    if kind not in ("received", "pending", "all"):
        raise HTTPException(status_code=400, detail="Report kind must be 'received', 'pending', or 'all'")

    items = _build_report_rows(kind)

    for g in items:
        age = _compute_age(g.get("aadhaar_dob", ""))
        g["age"] = age if age is not None else ""
        g["display_mobile"] = g["mobile"] or (g["family_mobiles"][0] if g.get("family_mobiles") else "")

    if format == "xlsx":
        xlsx_bytes = build_sheet_sequence_xlsx(items)
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="Vrindavan_Yatra_{kind}_List.xlsx"'},
        )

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
