import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from google import genai
from google.genai import types
from rapidfuzz import fuzz

from app.config import GEMINI_API_KEY, GEMINI_MODEL

HONORIFIC_RE = re.compile(
    r"\b(ben|bhai|kumar|bhabhi|fuva|shri|smt|mr|mrs|ms)\b", re.IGNORECASE
)


def _normalize_name(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[-_./,()]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _strip_honorifics(text: str) -> str:
    cleaned = HONORIFIC_RE.sub("", _normalize_name(text))
    return re.sub(r"\s+", " ", cleaned).strip()


def _is_garbage_filename_guess(name: str) -> bool:
    s = (name or "").strip()
    if not s or len(s) < 3:
        return True
    lower = s.lower()
    if any(w in lower for w in ("whatsapp", "image", "img", "scan", "document", "doc", "screenshot", "photo", "camscanner")):
        return True
    # Reject UUIDs / hex hashes (mostly hex digits + spaces)
    tokens = s.split()
    hex_tokens = sum(1 for t in tokens if re.fullmatch(r"[0-9a-fA-F]{4,}", t))
    if hex_tokens >= 2 or (len(tokens) >= 1 and sum(c.isdigit() for c in s) >= 6):
        return True
    return False


def extract_aadhaar_details(
    file_bytes: bytes, mime_type: str, filename: str
) -> Dict[str, Any]:
    """
    Uses Gemini Vision to extract name, father/husband name, DOB, gender, and last 4 digits
    from an Aadhaar card image or PDF. Falls back to gemini-3.5-flash-lite on quota/error,
    and avoids using random/UUID filenames as guest names.
    """
    stem = Path(filename).stem
    clean_guess = re.sub(r"(aadhaar|aadhar|adhar|card|front|back|scan|img|pdf|\d+)", " ", stem, flags=re.I)
    clean_guess = re.sub(r"[-_]+", " ", clean_guess).strip().title()
    safe_guess = "" if _is_garbage_filename_guess(stem) or _is_garbage_filename_guess(clean_guess) else clean_guess

    if not GEMINI_API_KEY:
        return {
            "ocr_used": "filename_fallback",
            "is_aadhaar": True,
            "full_name": safe_guess,
            "father_or_husband_name": "",
            "dob": "",
            "gender": "",
            "aadhaar_last4": "",
            "city": "",
            "note": "GEMINI_API_KEY not configured; using filename heuristic.",
        }

    prompt = (
        "You are an expert Indian Aadhaar card OCR extractor. "
        "Inspect this Aadhaar card image or PDF and extract the details in strict JSON:\n"
        "{\n"
        '  "is_aadhaar": true or false,\n'
        '  "full_name": "Full name in English as printed on the Aadhaar card",\n'
        '  "father_or_husband_name": "Father/Husband/Guardian name after S/O, W/O, D/O, C/O if visible, else empty string",\n'
        '  "dob": "DD/MM/YYYY or Year of Birth if visible, else empty string",\n'
        '  "gender": "Male or Female or Other, else empty string",\n'
        '  "aadhaar_last4": "Last 4 digits of the 12-digit Aadhaar number only, else empty string",\n'
        '  "city": "City/Town/District from address if visible, else empty string"\n'
        "}\n"
        "Return ONLY valid JSON."
    )

    client = genai.Client(api_key=GEMINI_API_KEY)
    models_to_try = [GEMINI_MODEL]
    if "gemini-3.5-flash-lite" not in models_to_try:
        models_to_try.append("gemini-3.5-flash-lite")

    last_exc = None
    for model_name in models_to_try:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.0,
                ),
            )
            raw_text = (response.text or "").strip()
            data = json.loads(raw_text)
            data["ocr_used"] = f"gemini_vision:{model_name}"
            return data
        except Exception as exc:
            last_exc = exc
            continue

    return {
        "ocr_used": "error_fallback",
        "is_aadhaar": True,
        "full_name": "",
        "father_or_husband_name": "",
        "dob": "",
        "gender": "",
        "aadhaar_last4": "",
        "city": "",
        "note": f"Gemini OCR error: {last_exc}",
    }


def match_guest(
    extracted: Dict[str, Any], guests: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Fuzzy-matches extracted Aadhaar details against all guests & families in the database.
    Returns top 5 candidates sorted by confidence score.
    """
    full_name = (extracted.get("full_name") or "").strip()
    guardian = (extracted.get("father_or_husband_name") or "").strip()
    city = (extracted.get("city") or "").strip()

    if not full_name and not guardian:
        return {
            "best_match": None,
            "confidence": 0,
            "auto_matched": False,
            "candidates": [],
        }

    norm_ext = _normalize_name(full_name)
    stripped_ext = _strip_honorifics(full_name)
    norm_guardian = _normalize_name(guardian)

    scored: List[Dict[str, Any]] = []
    for g in guests:
        g_name = g["name"]
        fam_name = g["family_name"]
        combined_target = f"{g_name} {fam_name}"

        norm_g = _normalize_name(g_name)
        stripped_g = _strip_honorifics(g_name)
        norm_fam = _normalize_name(fam_name)
        norm_comb = _normalize_name(combined_target)

        # Primary name score
        s1 = fuzz.token_set_ratio(norm_ext, norm_g)
        s2 = fuzz.token_set_ratio(stripped_ext, stripped_g) if stripped_ext and stripped_g else 0
        s3 = fuzz.token_set_ratio(norm_ext, norm_comb)
        s4 = fuzz.partial_ratio(stripped_ext, stripped_g) if stripped_ext and stripped_g else 0

        # If placeholder slot, match primarily against family name
        if g.get("is_placeholder"):
            base_score = fuzz.token_set_ratio(norm_ext, norm_fam) * 0.82
        else:
            base_score = max(s1, s2, s3 * 0.92, s4 * 0.88)

        # Guardian / middle-name / family-head boost
        if norm_guardian:
            g_boost = fuzz.token_set_ratio(norm_guardian, norm_fam)
            if g_boost >= 70:
                base_score = min(100.0, base_score + 8.0)

        # City boost (e.g. Surat in family name)
        if city and city.lower() in fam_name.lower():
            base_score = min(100.0, base_score + 4.0)

        # Slight preference for pending guests so duplicate family names pick the pending one
        if g.get("aadhaar_status") == "pending":
            base_score = min(100.0, base_score + 2.5)

        score_int = int(round(min(100.0, base_score)))
        scored.append(
            {
                "guest_id": g["id"],
                "guest_name": g["name"],
                "family_id": g["family_id"],
                "family_name": g["family_name"],
                "group_no": g["group_no"],
                "sheet_row": g["sheet_row"],
                "mobile": g["mobile"] or (g["family_mobiles"][0] if g.get("family_mobiles") else ""),
                "aadhaar_status": g["aadhaar_status"],
                "is_placeholder": bool(g.get("is_placeholder")),
                "score": score_int,
            }
        )

    scored.sort(key=lambda x: x["score"], reverse=True)
    top_candidates = scored[:6]
    best = top_candidates[0] if top_candidates else None
    confidence = best["score"] if best else 0

    return {
        "best_match": best,
        "confidence": confidence,
        "auto_matched": confidence >= 78,
        "candidates": top_candidates,
    }
