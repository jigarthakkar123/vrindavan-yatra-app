import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.config import DB_PATH


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS families (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sheet_row INTEGER NOT NULL,
                group_no TEXT DEFAULT '',
                family_name TEXT NOT NULL,
                person_count INTEGER DEFAULT 1,
                mobiles_json TEXT DEFAULT '[]',
                sheet_aadhar_received TEXT DEFAULT '',
                coming_by TEXT DEFAULT '',
                remarks TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS aadhaar_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                original_filename TEXT NOT NULL,
                content_type TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                file_data BLOB NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS guests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                family_id INTEGER NOT NULL REFERENCES families(id) ON DELETE CASCADE,
                member_index INTEGER NOT NULL,
                name TEXT NOT NULL,
                is_placeholder INTEGER DEFAULT 0,
                mobile TEXT DEFAULT '',
                aadhaar_status TEXT DEFAULT 'pending',
                aadhaar_last4 TEXT DEFAULT '',
                aadhaar_extracted_name TEXT DEFAULT '',
                aadhaar_dob TEXT DEFAULT '',
                aadhaar_gender TEXT DEFAULT '',
                aadhaar_file_id INTEGER REFERENCES aadhaar_files(id) ON DELETE SET NULL,
                uploaded_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS sync_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                details TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_guests_family ON guests(family_id);
            CREATE INDEX IF NOT EXISTS idx_guests_name ON guests(name);
            """
        )
        conn.execute("UPDATE guests SET aadhaar_status = 'pending' WHERE aadhaar_status = 'sheet_only'")


def log_sync(action: str, status: str, details: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO sync_logs (action, status, details, created_at) VALUES (?, ?, ?, ?)",
            (action, status, details, _now_iso()),
        )


def upsert_sheet_data(parsed_families: List[Dict[str, Any]]) -> Dict[str, int]:
    """
    Rebuilds families & guests from parsed Google Sheet rows while preserving
    uploaded Aadhaar files and extracted metadata for matching guests.
    """
    now = _now_iso()
    with get_conn() as conn:
        # Snapshot existing uploaded guest records keyed by (family_name_lower, member_index)
        # and also by (family_name_lower, guest_name_lower)
        existing_uploads_by_idx: Dict[tuple, Dict[str, Any]] = {}
        existing_uploads_by_name: Dict[tuple, Dict[str, Any]] = {}

        rows = conn.execute(
            """
            SELECT g.*, f.family_name
            FROM guests g
            JOIN families f ON f.id = g.family_id
            WHERE g.aadhaar_file_id IS NOT NULL OR g.aadhaar_status = 'received'
            """
        ).fetchall()

        for r in rows:
            item = dict(r)
            fam_key = item["family_name"].strip().lower()
            existing_uploads_by_idx[(fam_key, item["member_index"])] = item
            existing_uploads_by_name[(fam_key, item["name"].strip().lower())] = item

        # Clear families (cascades to guests; aadhaar_files remain intact)
        conn.execute("DELETE FROM guests")
        conn.execute("DELETE FROM families")

        fam_count = 0
        guest_count = 0

        for fam in parsed_families:
            cur = conn.execute(
                """
                INSERT INTO families (
                    sheet_row, group_no, family_name, person_count,
                    mobiles_json, sheet_aadhar_received, coming_by, remarks, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fam["sheet_row"],
                    fam["group_no"],
                    fam["family_name"],
                    fam["person_count"],
                    json.dumps(fam["mobiles"]),
                    fam["sheet_aadhar_received"],
                    fam["coming_by"],
                    fam["remarks"],
                    now,
                ),
            )
            family_id = cur.lastrowid
            fam_count += 1

            fam_key = fam["family_name"].strip().lower()
            sheet_yes = fam["sheet_aadhar_received"].strip().lower() in ("yes", "y", "done", "received", "true")

            for member in fam["members"]:
                m_idx = member["member_index"]
                m_name = member["name"]
                saved = existing_uploads_by_name.get((fam_key, m_name.strip().lower()))
                if not saved:
                    saved = existing_uploads_by_idx.get((fam_key, m_idx))

                if saved:
                    final_name = saved["name"] if member["is_placeholder"] and not saved["is_placeholder"] else m_name
                    if member["is_placeholder"] and saved.get("aadhaar_extracted_name"):
                        final_name = saved["aadhaar_extracted_name"]
                    conn.execute(
                        """
                        INSERT INTO guests (
                            family_id, member_index, name, is_placeholder, mobile,
                            aadhaar_status, aadhaar_last4, aadhaar_extracted_name,
                            aadhaar_dob, aadhaar_gender, aadhaar_file_id, uploaded_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            family_id,
                            m_idx,
                            final_name,
                            0 if saved.get("aadhaar_file_id") else (1 if member["is_placeholder"] else 0),
                            member["mobile"] or saved.get("mobile", ""),
                            "received",
                            saved.get("aadhaar_last4", ""),
                            saved.get("aadhaar_extracted_name", ""),
                            saved.get("aadhaar_dob", ""),
                            saved.get("aadhaar_gender", ""),
                            saved.get("aadhaar_file_id"),
                            saved.get("uploaded_at", now),
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO guests (
                            family_id, member_index, name, is_placeholder, mobile, aadhaar_status
                        ) VALUES (?, ?, ?, ?, ?, 'pending')
                        """,
                        (
                            family_id,
                            m_idx,
                            m_name,
                            1 if member["is_placeholder"] else 0,
                            member["mobile"],
                        ),
                    )
                guest_count += 1

        return {"families": fam_count, "guests": guest_count}


def get_all_families_with_guests() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        fam_rows = conn.execute(
            "SELECT * FROM families ORDER BY sheet_row ASC"
        ).fetchall()
        guest_rows = conn.execute(
            """
            SELECT g.*, af.original_filename, af.content_type, af.file_size
            FROM guests g
            LEFT JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            ORDER BY g.family_id ASC, g.member_index ASC
            """
        ).fetchall()

    guests_by_fam: Dict[int, List[Dict[str, Any]]] = {}
    for g in guest_rows:
        gd = dict(g)
        gd["has_file"] = gd["aadhaar_file_id"] is not None
        guests_by_fam.setdefault(gd["family_id"], []).append(gd)

    result = []
    for f in fam_rows:
        fd = dict(f)
        fd["mobiles"] = json.loads(fd.pop("mobiles_json", "[]") or "[]")
        members = guests_by_fam.get(fd["id"], [])
        fd["members"] = members
        fd["files_uploaded_count"] = sum(1 for m in members if m["has_file"])
        fd["received_count"] = sum(
            1 for m in members if m["aadhaar_status"] in ("received", "sheet_only")
        )
        fd["pending_count"] = sum(1 for m in members if m["aadhaar_status"] == "pending")
        result.append(fd)
    return result


def get_all_guests_flat() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT g.*, f.family_name, f.group_no, f.sheet_row, f.coming_by,
                   f.sheet_aadhar_received, f.mobiles_json,
                   af.original_filename, af.content_type, af.file_size
            FROM guests g
            JOIN families f ON f.id = g.family_id
            LEFT JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            ORDER BY f.sheet_row ASC, g.member_index ASC
            """
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["family_mobiles"] = json.loads(d.pop("mobiles_json", "[]") or "[]")
        d["has_file"] = d["aadhaar_file_id"] is not None
        out.append(d)
    return out


def save_aadhaar_for_guest(
    guest_id: int,
    filename: str,
    content_type: str,
    file_bytes: bytes,
    extracted: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    now = _now_iso()
    extracted = extracted or {}
    with get_conn() as conn:
        guest = conn.execute("SELECT * FROM guests WHERE id = ?", (guest_id,)).fetchone()
        if not guest:
            raise ValueError(f"Guest {guest_id} not found")

        cur = conn.execute(
            """
            INSERT INTO aadhaar_files (original_filename, content_type, file_size, file_data, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (filename, content_type, len(file_bytes), file_bytes, now),
        )
        file_id = cur.lastrowid

        extracted_name = (extracted.get("full_name") or "").strip()
        new_name = guest["name"]
        new_placeholder = guest["is_placeholder"]
        if guest["is_placeholder"] and extracted_name:
            new_name = extracted_name
            new_placeholder = 0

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
                file_id,
                now,
                guest_id,
            ),
        )

        # Update family sheet_aadhar_received locally
        fam_id = guest["family_id"]
        conn.execute(
            "UPDATE families SET sheet_aadhar_received = 'Yes', updated_at = ? WHERE id = ?",
            (now, fam_id),
        )
        fam = conn.execute("SELECT * FROM families WHERE id = ?", (fam_id,)).fetchone()
        members = conn.execute("SELECT * FROM guests WHERE family_id = ?", (fam_id,)).fetchall()
        return {
            "guest_id": guest_id,
            "guest_name": new_name,
            "family_id": fam_id,
            "family_name": fam["family_name"],
            "sheet_row": fam["sheet_row"],
            "file_id": file_id,
            "received_in_family": sum(1 for m in members if m["aadhaar_status"] in ("received", "sheet_only")),
            "total_in_family": len(members),
        }


def get_aadhaar_file_by_guest(guest_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT af.*, g.name as guest_name
            FROM guests g
            JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            WHERE g.id = ?
            """,
            (guest_id,),
        ).fetchone()
        return dict(row) if row else None


def get_all_uploaded_files() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT af.*, g.name as guest_name, f.family_name, f.group_no
            FROM guests g
            JOIN families f ON f.id = g.family_id
            JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            ORDER BY f.sheet_row ASC, g.member_index ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def get_stats() -> Dict[str, Any]:
    with get_conn() as conn:
        fam_total = conn.execute("SELECT COUNT(*) FROM families").fetchone()[0]
        guest_total = conn.execute("SELECT COUNT(*) FROM guests").fetchone()[0]
        received_files = conn.execute(
            "SELECT COUNT(*) FROM guests WHERE aadhaar_file_id IS NOT NULL"
        ).fetchone()[0]
        received_total = conn.execute(
            "SELECT COUNT(*) FROM guests WHERE aadhaar_status IN ('received', 'sheet_only')"
        ).fetchone()[0]
        pending_total = conn.execute(
            "SELECT COUNT(*) FROM guests WHERE aadhaar_status = 'pending'"
        ).fetchone()[0]
        fam_received = conn.execute(
            """
            SELECT COUNT(DISTINCT family_id) FROM guests
            WHERE aadhaar_status IN ('received', 'sheet_only')
            """
        ).fetchone()[0]
        fam_pending = fam_total - fam_received
        last_sync = conn.execute(
            "SELECT * FROM sync_logs ORDER BY id DESC LIMIT 1"
        ).fetchone()

    return {
        "total_groups": fam_total,
        "total_guests": guest_total,
        "aadhaar_received_guests": received_total,
        "aadhaar_files_uploaded": received_files,
        "aadhaar_pending_guests": pending_total,
        "families_received": fam_received,
        "families_pending": fam_pending,
        "last_sync": dict(last_sync) if last_sync else None,
    }


def add_guest_to_family(family_id: int, name: str, mobile: str = "") -> Dict[str, Any]:
    now = _now_iso()
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Guest name is required")

    with get_conn() as conn:
        fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
        if not fam:
            raise ValueError(f"Family {family_id} not found")

        max_idx = conn.execute(
            "SELECT COALESCE(MAX(member_index), 0) FROM guests WHERE family_id = ?",
            (family_id,),
        ).fetchone()[0]
        cur = conn.execute(
            """
            INSERT INTO guests (family_id, member_index, name, is_placeholder, mobile, aadhaar_status)
            VALUES (?, ?, ?, 0, ?, 'pending')
            """,
            (family_id, max_idx + 1, clean_name, mobile.strip()),
        )
        guest_id = cur.lastrowid

        members = conn.execute("SELECT * FROM guests WHERE family_id = ?", (family_id,)).fetchall()
        total_in_fam = len(members)
        received_in_fam = sum(
            1 for m in members if m["aadhaar_status"] in ("received", "sheet_only")
        )
        conn.execute(
            "UPDATE families SET person_count = ?, updated_at = ? WHERE id = ?",
            (total_in_fam, now, family_id),
        )
        return {
            "guest_id": guest_id,
            "guest_name": clean_name,
            "family_id": family_id,
            "family_name": fam["family_name"],
            "sheet_row": fam["sheet_row"],
            "new_person_count": total_in_fam,
            "received_in_family": received_in_fam,
            "total_in_family": total_in_fam,
        }


def remove_guest_from_family(guest_id: int) -> Dict[str, Any]:
    now = _now_iso()
    with get_conn() as conn:
        guest = conn.execute("SELECT * FROM guests WHERE id = ?", (guest_id,)).fetchone()
        if not guest:
            raise ValueError(f"Guest {guest_id} not found")

        fam_id = guest["family_id"]
        file_id = guest["aadhaar_file_id"]
        fam = conn.execute("SELECT * FROM families WHERE id = ?", (fam_id,)).fetchone()

        conn.execute("DELETE FROM guests WHERE id = ?", (guest_id,))
        if file_id:
            conn.execute("DELETE FROM aadhaar_files WHERE id = ?", (file_id,))

        members = conn.execute("SELECT * FROM guests WHERE family_id = ?", (fam_id,)).fetchall()
        total_in_fam = len(members)
        received_in_fam = sum(
            1 for m in members if m["aadhaar_status"] in ("received", "sheet_only")
        )
        conn.execute(
            "UPDATE families SET person_count = ?, updated_at = ? WHERE id = ?",
            (total_in_fam, now, fam_id),
        )
        return {
            "removed_guest_id": guest_id,
            "removed_name": guest["name"],
            "family_id": fam_id,
            "family_name": fam["family_name"],
            "sheet_row": fam["sheet_row"],
            "new_person_count": total_in_fam,
            "received_in_family": received_in_fam,
            "total_in_family": total_in_fam,
        }
