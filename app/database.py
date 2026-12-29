import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import psycopg
from psycopg.rows import dict_row

from app.config import DATABASE_URL, DB_PATH

IS_POSTGRES = bool(DATABASE_URL)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sql(query: str) -> str:
    return query.replace("?", "%s") if IS_POSTGRES else query


def _exec(conn, query: str, params: Tuple[Any, ...] = ()):
    return conn.execute(_sql(query), params)


def _insert_id(conn, query: str, params: Tuple[Any, ...] = ()) -> int:
    if IS_POSTGRES:
        row = conn.execute(_sql(query) + " RETURNING id", params).fetchone()
        return int(row["id"])
    cur = conn.execute(query, params)
    return int(cur.lastrowid)


@contextmanager
def get_conn():
    if IS_POSTGRES:
        conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db() -> None:
    with get_conn() as conn:
        if IS_POSTGRES:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS families (
                    id SERIAL PRIMARY KEY,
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
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS aadhaar_files (
                    id SERIAL PRIMARY KEY,
                    original_filename TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    file_data BYTEA NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS guests (
                    id SERIAL PRIMARY KEY,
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
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sync_logs (
                    id SERIAL PRIMARY KEY,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    details TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS train_tickets (
                    id SERIAL PRIMARY KEY,
                    guest_id INTEGER NOT NULL UNIQUE REFERENCES guests(id) ON DELETE CASCADE,
                    train_number TEXT DEFAULT '',
                    train_name TEXT DEFAULT '',
                    travel_date TEXT DEFAULT '',
                    departure_time TEXT DEFAULT '',
                    departure_station TEXT DEFAULT '',
                    arrival_station TEXT DEFAULT '',
                    coach_number TEXT DEFAULT '',
                    seat_number TEXT DEFAULT '',
                    berth_type TEXT DEFAULT '',
                    pnr TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_guests_family ON guests(family_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_guests_name ON guests(name);")
        else:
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

                CREATE TABLE IF NOT EXISTS train_tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guest_id INTEGER NOT NULL UNIQUE REFERENCES guests(id) ON DELETE CASCADE,
                    train_number TEXT DEFAULT '',
                    train_name TEXT DEFAULT '',
                    travel_date TEXT DEFAULT '',
                    departure_time TEXT DEFAULT '',
                    departure_station TEXT DEFAULT '',
                    arrival_station TEXT DEFAULT '',
                    coach_number TEXT DEFAULT '',
                    seat_number TEXT DEFAULT '',
                    berth_type TEXT DEFAULT '',
                    pnr TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_guests_family ON guests(family_id);
                CREATE INDEX IF NOT EXISTS idx_guests_name ON guests(name);
                """
            )
        _exec(conn, "UPDATE guests SET aadhaar_status = 'pending' WHERE aadhaar_status = 'sheet_only'")

        return_cols = [
            "return_train_number",
            "return_train_name",
            "return_date",
            "return_time",
            "return_from",
            "return_to",
            "return_coach",
            "return_seat",
            "return_berth",
            "return_pnr",
        ]
        if IS_POSTGRES:
            for col in return_cols:
                conn.execute(f"ALTER TABLE train_tickets ADD COLUMN IF NOT EXISTS {col} TEXT DEFAULT ''")
            conn.execute("ALTER TABLE guests ADD COLUMN IF NOT EXISTS booking_group TEXT DEFAULT ''")
            conn.execute("ALTER TABLE guests ADD COLUMN IF NOT EXISTS booking_group_at TEXT DEFAULT ''")
        else:
            existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(train_tickets)").fetchall()}
            for col in return_cols:
                if col not in existing_cols:
                    conn.execute(f"ALTER TABLE train_tickets ADD COLUMN {col} TEXT DEFAULT ''")
            guest_cols = {r[1] for r in conn.execute("PRAGMA table_info(guests)").fetchall()}
            if "booking_group" not in guest_cols:
                conn.execute("ALTER TABLE guests ADD COLUMN booking_group TEXT DEFAULT ''")
            if "booking_group_at" not in guest_cols:
                conn.execute("ALTER TABLE guests ADD COLUMN booking_group_at TEXT DEFAULT ''")


def log_sync(action: str, status: str, details: str = "") -> None:
    with get_conn() as conn:
        _exec(
            conn,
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
        existing_uploads_by_idx: Dict[tuple, Dict[str, Any]] = {}
        existing_uploads_by_name: Dict[tuple, Dict[str, Any]] = {}
        existing_trains_by_idx: Dict[tuple, Dict[str, Any]] = {}
        existing_trains_by_name: Dict[tuple, Dict[str, Any]] = {}

        rows = _exec(
            conn,
            """
            SELECT g.*, f.family_name
            FROM guests g
            JOIN families f ON f.id = g.family_id
            WHERE g.aadhaar_file_id IS NOT NULL
               OR g.aadhaar_status = 'received'
               OR (g.booking_group IS NOT NULL AND g.booking_group != '')
            """,
        ).fetchall()

        for r in rows:
            item = dict(r)
            fam_key = item["family_name"].strip().lower()
            existing_uploads_by_idx[(fam_key, item["member_index"])] = item
            existing_uploads_by_name[(fam_key, item["name"].strip().lower())] = item

        t_rows = _exec(
            conn,
            """
            SELECT tt.*, g.member_index, g.name AS guest_name, f.family_name
            FROM train_tickets tt
            JOIN guests g ON g.id = tt.guest_id
            JOIN families f ON f.id = g.family_id
            """,
        ).fetchall()
        for tr in t_rows:
            td = dict(tr)
            fam_key = td["family_name"].strip().lower()
            existing_trains_by_idx[(fam_key, td["member_index"])] = td
            existing_trains_by_name[(fam_key, td["guest_name"].strip().lower())] = td

        _exec(conn, "DELETE FROM train_tickets")
        _exec(conn, "DELETE FROM guests")
        _exec(conn, "DELETE FROM families")

        fam_count = 0
        guest_count = 0

        for fam in parsed_families:
            family_id = _insert_id(
                conn,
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
            fam_count += 1
            fam_key = fam["family_name"].strip().lower()

            for member in fam["members"]:
                m_idx = member["member_index"]
                m_name = member["name"]
                saved = existing_uploads_by_name.get((fam_key, m_name.strip().lower()))
                if not saved:
                    saved = existing_uploads_by_idx.get((fam_key, m_idx))

                if saved:
                    has_aadhaar = saved.get("aadhaar_file_id") is not None or saved.get("aadhaar_status") == "received"
                    final_name = saved["name"] if member["is_placeholder"] and not saved["is_placeholder"] else m_name
                    if member["is_placeholder"] and saved.get("aadhaar_extracted_name"):
                        final_name = saved["aadhaar_extracted_name"]
                    new_guest_id = _insert_id(
                        conn,
                        """
                        INSERT INTO guests (
                            family_id, member_index, name, is_placeholder, mobile,
                            aadhaar_status, aadhaar_last4, aadhaar_extracted_name,
                            aadhaar_dob, aadhaar_gender, aadhaar_file_id, uploaded_at, booking_group
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            family_id,
                            m_idx,
                            final_name,
                            0 if saved.get("aadhaar_file_id") else (1 if member["is_placeholder"] else 0),
                            member["mobile"] or saved.get("mobile", ""),
                            "received" if has_aadhaar else "pending",
                            saved.get("aadhaar_last4", ""),
                            saved.get("aadhaar_extracted_name", ""),
                            saved.get("aadhaar_dob", ""),
                            saved.get("aadhaar_gender", ""),
                            saved.get("aadhaar_file_id"),
                            saved.get("uploaded_at", now) if has_aadhaar else "",
                            saved.get("booking_group", "") or "",
                        ),
                    )
                else:
                    new_guest_id = _insert_id(
                        conn,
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
                saved_train = existing_trains_by_name.get((fam_key, m_name.strip().lower())) or existing_trains_by_idx.get((fam_key, m_idx))
                if saved_train:
                    _exec(
                        conn,
                        """
                        INSERT INTO train_tickets (
                            guest_id, train_number, train_name, travel_date, departure_time,
                            departure_station, arrival_station, coach_number, seat_number,
                            berth_type, pnr, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_guest_id,
                            saved_train.get("train_number", ""),
                            saved_train.get("train_name", ""),
                            saved_train.get("travel_date", ""),
                            saved_train.get("departure_time", ""),
                            saved_train.get("departure_station", ""),
                            saved_train.get("arrival_station", ""),
                            saved_train.get("coach_number", ""),
                            saved_train.get("seat_number", ""),
                            saved_train.get("berth_type", ""),
                            saved_train.get("pnr", ""),
                            saved_train.get("updated_at", now),
                        ),
                    )
                guest_count += 1

        return {"families": fam_count, "guests": guest_count}


def get_all_families_with_guests() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        fam_rows = _exec(conn, "SELECT * FROM families ORDER BY LOWER(family_name) ASC, sheet_row ASC").fetchall()
        guest_rows = _exec(
            conn,
            """
            SELECT g.*, af.original_filename, af.content_type, af.file_size,
                   tt.train_number, tt.train_name, tt.travel_date, tt.departure_time,
                   tt.departure_station, tt.arrival_station, tt.coach_number,
                   tt.seat_number, tt.berth_type, tt.pnr,
                   tt.return_train_number, tt.return_train_name, tt.return_date, tt.return_time,
                   tt.return_from, tt.return_to, tt.return_coach,
                   tt.return_seat, tt.return_berth, tt.return_pnr
            FROM guests g
            LEFT JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            LEFT JOIN train_tickets tt ON tt.guest_id = g.id
            ORDER BY g.family_id ASC, g.member_index ASC
            """,
        ).fetchall()

    guests_by_fam: Dict[int, List[Dict[str, Any]]] = {}
    for g in guest_rows:
        gd = dict(g)
        gd["has_file"] = gd["aadhaar_file_id"] is not None
        train_fields = {
            "train_number": gd.pop("train_number", "") or "",
            "train_name": gd.pop("train_name", "") or "",
            "travel_date": gd.pop("travel_date", "") or "",
            "departure_time": gd.pop("departure_time", "") or "",
            "departure_station": gd.pop("departure_station", "") or "",
            "arrival_station": gd.pop("arrival_station", "") or "",
            "coach_number": gd.pop("coach_number", "") or "",
            "seat_number": gd.pop("seat_number", "") or "",
            "berth_type": gd.pop("berth_type", "") or "",
            "pnr": gd.pop("pnr", "") or "",
            "return_train_number": gd.pop("return_train_number", "") or "",
            "return_train_name": gd.pop("return_train_name", "") or "",
            "return_date": gd.pop("return_date", "") or "",
            "return_time": gd.pop("return_time", "") or "",
            "return_from": gd.pop("return_from", "") or "",
            "return_to": gd.pop("return_to", "") or "",
            "return_coach": gd.pop("return_coach", "") or "",
            "return_seat": gd.pop("return_seat", "") or "",
            "return_berth": gd.pop("return_berth", "") or "",
            "return_pnr": gd.pop("return_pnr", "") or "",
        }
        gd["train_ticket"] = train_fields if any(train_fields.values()) else None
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
        rows = _exec(
            conn,
            """
            SELECT g.*, f.family_name, f.group_no, f.sheet_row, f.coming_by,
                   f.sheet_aadhar_received, f.mobiles_json,
                   af.original_filename, af.content_type, af.file_size
            FROM guests g
            JOIN families f ON f.id = g.family_id
            LEFT JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            ORDER BY LOWER(f.family_name) ASC, g.member_index ASC
            """,
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["family_mobiles"] = json.loads(d.pop("mobiles_json", "[]") or "[]")
        d["has_file"] = d["aadhaar_file_id"] is not None
        out.append(d)
    return out


def save_pending_file(filename: str, content_type: str, file_bytes: bytes) -> int:
    with get_conn() as conn:
        return _insert_id(
            conn,
            """
            INSERT INTO aadhaar_files (original_filename, content_type, file_size, file_data, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (filename, content_type, len(file_bytes), file_bytes, _now_iso()),
        )


def confirm_pending_file(
    pending_file_id: int,
    guest_id: int,
    extracted: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    now = _now_iso()
    extracted = extracted or {}
    with get_conn() as conn:
        f_row = _exec(conn, "SELECT id FROM aadhaar_files WHERE id = ?", (pending_file_id,)).fetchone()
        if not f_row:
            raise ValueError("Pending file not found")
        guest = _exec(conn, "SELECT * FROM guests WHERE id = ?", (guest_id,)).fetchone()
        if not guest:
            raise ValueError("Guest not found")

        extracted_name = (extracted.get("full_name") or "").strip().upper()
        new_name = guest["name"].upper()
        new_placeholder = guest["is_placeholder"]
        if guest["is_placeholder"] and extracted_name:
            new_name = extracted_name
            new_placeholder = 0

        _exec(
            conn,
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
                pending_file_id,
                now,
                guest_id,
            ),
        )
        fam_id = guest["family_id"]
        _exec(
            conn,
            "UPDATE families SET sheet_aadhar_received = 'Yes', updated_at = ? WHERE id = ?",
            (now, fam_id),
        )
        fam = _exec(conn, "SELECT * FROM families WHERE id = ?", (fam_id,)).fetchone()
        members = _exec(conn, "SELECT * FROM guests WHERE family_id = ?", (fam_id,)).fetchall()

        return {
            "guest_id": guest_id,
            "guest_name": new_name,
            "family_id": fam_id,
            "family_name": fam["family_name"],
            "sheet_row": fam["sheet_row"],
            "received_in_family": sum(1 for m in members if m["aadhaar_status"] in ("received", "sheet_only")),
            "total_in_family": len(members),
        }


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
        guest = _exec(conn, "SELECT * FROM guests WHERE id = ?", (guest_id,)).fetchone()
        if not guest:
            raise ValueError(f"Guest {guest_id} not found")

        file_id = _insert_id(
            conn,
            """
            INSERT INTO aadhaar_files (original_filename, content_type, file_size, file_data, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (filename, content_type, len(file_bytes), file_bytes, now),
        )

        extracted_name = (extracted.get("full_name") or "").strip().upper()
        new_name = guest["name"].upper()
        new_placeholder = guest["is_placeholder"]
        if guest["is_placeholder"] and extracted_name:
            new_name = extracted_name
            new_placeholder = 0

        _exec(
            conn,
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

        fam_id = guest["family_id"]
        _exec(
            conn,
            "UPDATE families SET sheet_aadhar_received = 'Yes', updated_at = ? WHERE id = ?",
            (now, fam_id),
        )
        fam = _exec(conn, "SELECT * FROM families WHERE id = ?", (fam_id,)).fetchone()
        members = _exec(conn, "SELECT * FROM guests WHERE family_id = ?", (fam_id,)).fetchall()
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
        row = _exec(
            conn,
            """
            SELECT af.*, g.name as guest_name
            FROM guests g
            JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            WHERE g.id = ?
            """,
            (guest_id,),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["file_data"] = bytes(d["file_data"])
        return d


def get_all_uploaded_files() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = _exec(
            conn,
            """
            SELECT af.*, g.name as guest_name, g.aadhaar_extracted_name, g.aadhaar_last4,
                   f.family_name, f.group_no
            FROM guests g
            JOIN families f ON f.id = g.family_id
            JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            ORDER BY LOWER(f.family_name) ASC, g.member_index ASC
            """,
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["file_data"] = bytes(d["file_data"])
            out.append(d)
        return out


def get_uploaded_files_metadata() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = _exec(
            conn,
            """
            SELECT af.id AS file_id, af.original_filename, af.content_type,
                   g.name AS guest_name, g.aadhaar_extracted_name, g.aadhaar_last4,
                   f.family_name, f.group_no
            FROM guests g
            JOIN families f ON f.id = g.family_id
            JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            ORDER BY LOWER(f.family_name) ASC, g.member_index ASC
            """,
        ).fetchall()
        return [dict(r) for r in rows]


def get_file_bytes_by_id(file_id: int) -> Optional[bytes]:
    with get_conn() as conn:
        row = _exec(conn, "SELECT file_data FROM aadhaar_files WHERE id = ?", (file_id,)).fetchone()
        if not row:
            return None
        return bytes(row["file_data"])


@contextmanager
def open_file_fetcher():
    """Yields a single-connection fetcher(file_id) -> bytes to avoid N+1 TLS handshakes."""
    with get_conn() as conn:
        def _fetch(file_id: int) -> Optional[bytes]:
            row = _exec(conn, "SELECT file_data FROM aadhaar_files WHERE id = ?", (file_id,)).fetchone()
            return bytes(row["file_data"]) if row else None
        yield _fetch


def get_stats() -> Dict[str, Any]:
    with get_conn() as conn:
        def scalar(sql: str) -> int:
            row = _exec(conn, sql).fetchone()
            return int(list(dict(row).values())[0])

        fam_total = scalar("SELECT COUNT(*) FROM families")
        guest_total = scalar("SELECT COUNT(*) FROM guests")
        received_files = scalar("SELECT COUNT(*) FROM guests WHERE aadhaar_file_id IS NOT NULL")
        received_total = scalar("SELECT COUNT(*) FROM guests WHERE aadhaar_status IN ('received', 'sheet_only')")
        pending_total = scalar("SELECT COUNT(*) FROM guests WHERE aadhaar_status = 'pending'")
        fam_received = scalar(
            "SELECT COUNT(DISTINCT family_id) FROM guests WHERE aadhaar_status IN ('received', 'sheet_only')"
        )
        fam_pending = fam_total - fam_received
        last_sync = _exec(conn, "SELECT * FROM sync_logs ORDER BY id DESC LIMIT 1").fetchone()

    return {
        "total_groups": fam_total,
        "total_guests": guest_total,
        "aadhaar_received_guests": received_total,
        "aadhaar_files_uploaded": received_files,
        "aadhaar_pending_guests": pending_total,
        "families_received": fam_received,
        "families_pending": fam_pending,
        "database_mode": "postgresql" if IS_POSTGRES else "sqlite_local",
        "last_sync": dict(last_sync) if last_sync else None,
    }


def add_guest_to_family(family_id: int, name: str, mobile: str = "") -> Dict[str, Any]:
    now = _now_iso()
    clean_name = name.strip().upper()
    if not clean_name:
        raise ValueError("Guest name is required")

    with get_conn() as conn:
        fam = _exec(conn, "SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
        if not fam:
            raise ValueError(f"Family {family_id} not found")

        row_max = _exec(
            conn,
            "SELECT COALESCE(MAX(member_index), 0) AS mx FROM guests WHERE family_id = ?",
            (family_id,),
        ).fetchone()
        max_idx = int(dict(row_max)["mx"])
        guest_id = _insert_id(
            conn,
            """
            INSERT INTO guests (family_id, member_index, name, is_placeholder, mobile, aadhaar_status)
            VALUES (?, ?, ?, 0, ?, 'pending')
            """,
            (family_id, max_idx + 1, clean_name, mobile.strip()),
        )

        members = _exec(conn, "SELECT * FROM guests WHERE family_id = ?", (family_id,)).fetchall()
        total_in_fam = len(members)
        received_in_fam = sum(
            1 for m in members if m["aadhaar_status"] in ("received", "sheet_only")
        )
        _exec(
            conn,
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
        guest = _exec(conn, "SELECT * FROM guests WHERE id = ?", (guest_id,)).fetchone()
        if not guest:
            raise ValueError(f"Guest {guest_id} not found")

        fam_id = guest["family_id"]
        file_id = guest["aadhaar_file_id"]
        fam = _exec(conn, "SELECT * FROM families WHERE id = ?", (fam_id,)).fetchone()

        _exec(conn, "DELETE FROM guests WHERE id = ?", (guest_id,))
        if file_id:
            _exec(conn, "DELETE FROM aadhaar_files WHERE id = ?", (file_id,))

        members = _exec(conn, "SELECT * FROM guests WHERE family_id = ?", (fam_id,)).fetchall()
        total_in_fam = len(members)
        received_in_fam = sum(
            1 for m in members if m["aadhaar_status"] in ("received", "sheet_only")
        )
        _exec(
            conn,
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


def _upsert_single_train(conn, guest_id: int, data: Dict[str, str], now: str) -> None:
    existing = _exec(conn, "SELECT id FROM train_tickets WHERE guest_id = ?", (guest_id,)).fetchone()
    if existing:
        _exec(
            conn,
            """
            UPDATE train_tickets
            SET train_number = ?, train_name = ?, travel_date = ?, departure_time = ?,
                departure_station = ?, arrival_station = ?, coach_number = ?,
                seat_number = ?, berth_type = ?, pnr = ?,
                return_train_number = ?, return_train_name = ?, return_date = ?, return_time = ?,
                return_from = ?, return_to = ?, return_coach = ?,
                return_seat = ?, return_berth = ?, return_pnr = ?, updated_at = ?
            WHERE guest_id = ?
            """,
            (
                data["train_number"],
                data["train_name"],
                data["travel_date"],
                data["departure_time"],
                data["departure_station"],
                data["arrival_station"],
                data["coach_number"],
                data["seat_number"],
                data["berth_type"],
                data["pnr"],
                data["return_train_number"],
                data["return_train_name"],
                data["return_date"],
                data["return_time"],
                data["return_from"],
                data["return_to"],
                data["return_coach"],
                data["return_seat"],
                data["return_berth"],
                data["return_pnr"],
                now,
                guest_id,
            ),
        )
    else:
        _exec(
            conn,
            """
            INSERT INTO train_tickets (
                guest_id, train_number, train_name, travel_date, departure_time,
                departure_station, arrival_station, coach_number, seat_number,
                berth_type, pnr,
                return_train_number, return_train_name, return_date, return_time,
                return_from, return_to, return_coach, return_seat, return_berth, return_pnr,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guest_id,
                data["train_number"],
                data["train_name"],
                data["travel_date"],
                data["departure_time"],
                data["departure_station"],
                data["arrival_station"],
                data["coach_number"],
                data["seat_number"],
                data["berth_type"],
                data["pnr"],
                data["return_train_number"],
                data["return_train_name"],
                data["return_date"],
                data["return_time"],
                data["return_from"],
                data["return_to"],
                data["return_coach"],
                data["return_seat"],
                data["return_berth"],
                data["return_pnr"],
                now,
            ),
        )


def save_train_ticket(
    guest_id: int,
    ticket: Dict[str, Any],
    apply_common_to_family: bool = False,
) -> Dict[str, Any]:
    now = _now_iso()
    clean = {
        "train_number": (ticket.get("train_number") or "").strip(),
        "train_name": (ticket.get("train_name") or "").strip(),
        "travel_date": (ticket.get("travel_date") or "").strip(),
        "departure_time": (ticket.get("departure_time") or "").strip(),
        "departure_station": (ticket.get("departure_station") or "").strip(),
        "arrival_station": (ticket.get("arrival_station") or "").strip(),
        "coach_number": (ticket.get("coach_number") or "").strip().upper(),
        "seat_number": (ticket.get("seat_number") or "").strip(),
        "berth_type": (ticket.get("berth_type") or "").strip(),
        "pnr": (ticket.get("pnr") or "").strip(),
        "return_train_number": (ticket.get("return_train_number") or "").strip(),
        "return_train_name": (ticket.get("return_train_name") or "").strip(),
        "return_date": (ticket.get("return_date") or "").strip(),
        "return_time": (ticket.get("return_time") or "").strip(),
        "return_from": (ticket.get("return_from") or "").strip(),
        "return_to": (ticket.get("return_to") or "").strip(),
        "return_coach": (ticket.get("return_coach") or "").strip().upper(),
        "return_seat": (ticket.get("return_seat") or "").strip(),
        "return_berth": (ticket.get("return_berth") or "").strip(),
        "return_pnr": (ticket.get("return_pnr") or "").strip(),
    }

    with get_conn() as conn:
        row = _exec(
            conn,
            """
            SELECT g.id, g.name, g.family_id, f.family_name, f.coming_by
            FROM guests g
            JOIN families f ON f.id = g.family_id
            WHERE g.id = ?
            """,
            (guest_id,),
        ).fetchone()
        if not row:
            raise ValueError(f"Guest {guest_id} not found")

        if "train" not in (row["coming_by"] or "").lower():
            raise ValueError(
                f"Family '{row['family_name']}' is not marked as 'Train' in Google Sheet (Coming By: '{row['coming_by'] or 'Not set'}')"
            )

        _upsert_single_train(conn, guest_id, clean, now)

        updated_count = 1
        if apply_common_to_family:
            siblings = _exec(
                conn,
                "SELECT id FROM guests WHERE family_id = ? AND id != ?",
                (row["family_id"], guest_id),
            ).fetchall()
            for sib in siblings:
                sib_id = sib["id"]
                existing_sib = _exec(
                    conn,
                    "SELECT seat_number, berth_type, return_seat, return_berth FROM train_tickets WHERE guest_id = ?",
                    (sib_id,),
                ).fetchone()
                sib_data = dict(clean)
                sib_data["seat_number"] = existing_sib["seat_number"] if existing_sib else ""
                sib_data["berth_type"] = existing_sib["berth_type"] if existing_sib else ""
                sib_data["return_seat"] = existing_sib["return_seat"] if existing_sib else ""
                sib_data["return_berth"] = existing_sib["return_berth"] if existing_sib else ""
                _upsert_single_train(conn, sib_id, sib_data, now)
                updated_count += 1

        return {
            "guest_id": guest_id,
            "guest_name": row["name"],
            "family_id": row["family_id"],
            "family_name": row["family_name"],
            "updated_members": updated_count,
        }


def create_new_family(
    family_name: str,
    person_count: int = 1,
    mobiles: Optional[List[str]] = None,
    coming_by: str = "",
    remarks: str = "",
    member_names: Optional[List[str]] = None,
    sheet_row: Optional[int] = None,
    group_no: str = "",
) -> Dict[str, Any]:
    now = _now_iso()
    clean_fam = family_name.strip().upper()
    if not clean_fam:
        raise ValueError("Family or guest name is required")

    mobiles = [m.strip() for m in (mobiles or []) if m.strip()]
    member_names = [m.strip().upper() for m in (member_names or []) if m.strip()]
    person_count = max(1, person_count, len(member_names))

    with get_conn() as conn:
        if sheet_row is None:
            r_max = _exec(conn, "SELECT COALESCE(MAX(sheet_row), 7) AS mx FROM families").fetchone()
            sheet_row = int(dict(r_max)["mx"]) + 2
        if not group_no:
            c_row = _exec(conn, "SELECT COUNT(*) AS cnt FROM families").fetchone()
            group_no = str(int(dict(c_row)["cnt"]) + 1)

        family_id = _insert_id(
            conn,
            """
            INSERT INTO families (
                sheet_row, group_no, family_name, person_count,
                mobiles_json, sheet_aadhar_received, coming_by, remarks, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'No', ?, ?, ?)
            """,
            (
                sheet_row,
                group_no,
                clean_fam,
                person_count,
                json.dumps(mobiles),
                coming_by.strip(),
                remarks.strip(),
                now,
            ),
        )

        created_guests = []
        if member_names:
            for idx, m_name in enumerate(member_names, start=1):
                mob = mobiles[idx - 1] if idx - 1 < len(mobiles) else (mobiles[0] if mobiles else "")
                gid = _insert_id(
                    conn,
                    """
                    INSERT INTO guests (family_id, member_index, name, is_placeholder, mobile, aadhaar_status)
                    VALUES (?, ?, ?, 0, ?, 'pending')
                    """,
                    (family_id, idx, m_name, mob),
                )
                created_guests.append({"id": gid, "name": m_name})
            for idx in range(len(member_names) + 1, person_count + 1):
                mob = mobiles[idx - 1] if idx - 1 < len(mobiles) else (mobiles[0] if mobiles else "")
                p_name = f"{clean_fam} (Member {idx})"
                gid = _insert_id(
                    conn,
                    """
                    INSERT INTO guests (family_id, member_index, name, is_placeholder, mobile, aadhaar_status)
                    VALUES (?, ?, ?, 1, ?, 'pending')
                    """,
                    (family_id, idx, p_name, mob),
                )
                created_guests.append({"id": gid, "name": p_name})
        else:
            mob1 = mobiles[0] if mobiles else ""
            gid1 = _insert_id(
                conn,
                """
                INSERT INTO guests (family_id, member_index, name, is_placeholder, mobile, aadhaar_status)
                VALUES (?, 1, ?, 0, ?, 'pending')
                """,
                (family_id, clean_fam, mob1),
            )
            created_guests.append({"id": gid1, "name": clean_fam})
            for idx in range(2, person_count + 1):
                mob = mobiles[idx - 1] if idx - 1 < len(mobiles) else mob1
                p_name = f"{clean_fam} (Member {idx})"
                gid = _insert_id(
                    conn,
                    """
                    INSERT INTO guests (family_id, member_index, name, is_placeholder, mobile, aadhaar_status)
                    VALUES (?, ?, ?, 1, ?, 'pending')
                    """,
                    (family_id, idx, p_name, mob),
                )
                created_guests.append({"id": gid, "name": p_name})

        return {
            "family_id": family_id,
            "group_no": group_no,
            "family_name": clean_fam,
            "sheet_row": sheet_row,
            "person_count": person_count,
            "guests": created_guests,
        }


def find_duplicate_aadhaar(
    last4: str, extracted_name: str, exclude_guest_id: Optional[int] = None
) -> Optional[Dict[str, Any]]:
    clean_last4 = (last4 or "").strip()
    if len(clean_last4) != 4:
        return None
    with get_conn() as conn:
        rows = _exec(
            conn,
            """
            SELECT g.id, g.name, g.aadhaar_extracted_name, g.aadhaar_last4, f.family_name
            FROM guests g
            JOIN families f ON f.id = g.family_id
            WHERE g.aadhaar_last4 = ? AND g.aadhaar_file_id IS NOT NULL
            """,
            (clean_last4,),
        ).fetchall()
    for r in rows:
        d = dict(r)
        if exclude_guest_id and d["id"] == exclude_guest_id:
            continue
        existing_name = (d.get("aadhaar_extracted_name") or d.get("name") or "").lower().strip()
        cand_name = (extracted_name or "").lower().strip()
        if not cand_name or not existing_name:
            return d
        # Same first word or strong overlap with same last 4 digits
        if cand_name.split()[0] == existing_name.split()[0] or cand_name == existing_name:
            return d
    return None


def clear_guest_aadhaar(guest_id: int) -> Dict[str, Any]:
    now = _now_iso()
    with get_conn() as conn:
        guest = _exec(conn, "SELECT * FROM guests WHERE id = ?", (guest_id,)).fetchone()
        if not guest:
            raise ValueError(f"Guest {guest_id} not found")

        fam_id = guest["family_id"]
        file_id = guest["aadhaar_file_id"]
        _exec(
            conn,
            """
            UPDATE guests
            SET aadhaar_status = 'pending',
                aadhaar_last4 = '',
                aadhaar_extracted_name = '',
                aadhaar_dob = '',
                aadhaar_gender = '',
                aadhaar_file_id = NULL,
                uploaded_at = ''
            WHERE id = ?
            """,
            (guest_id,),
        )
        if file_id:
            _exec(conn, "DELETE FROM aadhaar_files WHERE id = ?", (file_id,))

        fam = _exec(conn, "SELECT * FROM families WHERE id = ?", (fam_id,)).fetchone()
        members = _exec(conn, "SELECT * FROM guests WHERE family_id = ?", (fam_id,)).fetchall()
        received_in_fam = sum(
            1 for m in members if m["aadhaar_status"] in ("received", "sheet_only")
        )
        _exec(
            conn,
            "UPDATE families SET sheet_aadhar_received = ?, updated_at = ? WHERE id = ?",
            ("Yes" if received_in_fam >= len(members) and len(members) > 0 else "No", now, fam_id),
        )
        return {
            "guest_id": guest_id,
            "guest_name": guest["name"],
            "family_id": fam_id,
            "family_name": fam["family_name"],
            "sheet_row": fam["sheet_row"],
            "received_in_family": received_in_fam,
            "total_in_family": len(members),
        }


def get_missing_ocr_guests() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = _exec(
            conn,
            """
            SELECT g.id, g.name, g.aadhaar_extracted_name, g.aadhaar_last4,
                   af.original_filename, af.content_type, af.file_data
            FROM guests g
            JOIN aadhaar_files af ON af.id = g.aadhaar_file_id
            WHERE (g.aadhaar_last4 = '' OR g.aadhaar_last4 IS NULL)
               OR (g.aadhaar_extracted_name = '' OR g.aadhaar_extracted_name IS NULL)
            ORDER BY g.id ASC
            """,
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["file_data"] = bytes(d["file_data"])
        out.append(d)
    return out


def update_guest_ocr_fields(guest_id: int, extracted: Dict[str, Any]) -> None:
    with get_conn() as conn:
        _exec(
            conn,
            """
            UPDATE guests
            SET aadhaar_extracted_name = ?,
                aadhaar_last4 = ?,
                aadhaar_dob = ?,
                aadhaar_gender = ?
            WHERE id = ?
            """,
            (
                (extracted.get("full_name") or "").strip(),
                (extracted.get("aadhaar_last4") or "")[:4],
                extracted.get("dob") or "",
                extracted.get("gender") or "",
                guest_id,
            ),
        )


def update_family_travel_mode(family_id: int, coming_by: str) -> Dict[str, Any]:
    now = _now_iso()
    clean_mode = coming_by.strip()
    with get_conn() as conn:
        fam = _exec(conn, "SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
        if not fam:
            raise ValueError(f"Family {family_id} not found")
        _exec(
            conn,
            "UPDATE families SET coming_by = ?, updated_at = ? WHERE id = ?",
            (clean_mode, now, family_id),
        )
        return {
            "family_id": family_id,
            "family_name": fam["family_name"],
            "sheet_row": fam["sheet_row"],
            "coming_by": clean_mode,
        }


def assign_booking_group(guest_id: int, booking_group: str) -> Dict[str, Any]:
    clean_group = (booking_group or "").strip().upper()
    now = _now_iso() if clean_group else ""
    with get_conn() as conn:
        guest = _exec(conn, "SELECT * FROM guests WHERE id = ?", (guest_id,)).fetchone()
        if not guest:
            raise ValueError(f"Guest {guest_id} not found")

        if clean_group:
            row = _exec(
                conn,
                "SELECT COUNT(*) AS cnt FROM guests WHERE booking_group = ? AND id != ?",
                (clean_group, guest_id),
            ).fetchone()
            cnt = int(dict(row)["cnt"])
            if cnt >= 6:
                raise ValueError(
                    f"Group '{clean_group}' is already FULL (6/6 passengers). Please select another group."
                )

        _exec(
            conn,
            "UPDATE guests SET booking_group = ?, booking_group_at = ? WHERE id = ?",
            (clean_group, now, guest_id),
        )
        return {
            "guest_id": guest_id,
            "guest_name": guest["name"],
            "booking_group": clean_group,
        }


def bulk_assign_booking_groups(assignments: List[Tuple[int, str]]) -> int:
    with get_conn() as conn:
        for gid, grp in assignments:
            _exec(
                conn,
                "UPDATE guests SET booking_group = ? WHERE id = ?",
                (grp.strip().upper(), gid),
            )
        return len(assignments)
