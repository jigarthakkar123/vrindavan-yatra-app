import gc
import io
import math
from typing import Any, Callable, Dict, List, Optional

import pymupdf
from PIL import Image, ImageChops, ImageOps


def _trim_white_margins(img: Image.Image, threshold: int = 248, pad: int = 8) -> Image.Image:
    """Gently trims excessive white margins on an already-downscaled RGB image."""
    rgb = img.convert("RGB")
    bg = Image.new("RGB", rgb.size, (255, 255, 255))
    diff = ImageChops.difference(rgb, bg)
    gray = diff.convert("L").point(lambda p: 255 if p > (255 - threshold) else 0)
    bbox = gray.getbbox()
    bg.close()
    diff.close()
    gray.close()
    if not bbox:
        return rgb
    x0, y0, x1, y1 = bbox
    x0 = max(0, x0 - pad)
    y0 = max(0, y0 - pad)
    x1 = min(rgb.width, x1 + pad)
    y1 = min(rgb.height, y1 + pad)
    if (x1 - x0) * (y1 - y0) < rgb.width * rgb.height * 0.92:
        return rgb.crop((x0, y0, x1, y1))
    return rgb


def _to_printable_image_bytes(
    file_bytes: bytes, content_type: str, filename: str
) -> Optional[bytes]:
    """Converts an Aadhaar PDF or image into a compact, upright JPEG with minimal RAM."""
    is_pdf = "pdf" in (content_type or "").lower() or filename.lower().endswith(".pdf")
    try:
        if is_pdf:
            src = pymupdf.open(stream=file_bytes, filetype="pdf")
            if len(src) == 0:
                src.close()
                return None
            page = src[0]
            pix = page.get_pixmap(dpi=96, alpha=False)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            src.close()
            del pix
        else:
            img = Image.open(io.BytesIO(file_bytes))
            img = ImageOps.exif_transpose(img).convert("RGB")

        # Downscale FIRST so white-margin trim uses < 1 MB RAM
        img.thumbnail((600, 600), Image.Resampling.LANCZOS)
        img = _trim_white_margins(img)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=75, optimize=True)
        img.close()
        return out.getvalue()
    except Exception:
        return None


def build_aadhaar_8_per_a4_pdf(
    records: List[Dict[str, Any]],
    fetch_bytes: Optional[Callable[[int], Optional[bytes]]] = None,
) -> bytes:
    """
    Arranges all uploaded Aadhaar cards into an A4 PDF with 8 cards per page (2 cols x 4 rows),
    fetching 1 file at a time and shrinking MuPDF's C++ cache every page.
    """
    doc = pymupdf.open()
    a4_w, a4_h = 595.0, 842.0
    margin_x = 18.0
    margin_top = 30.0
    margin_bottom = 16.0
    col_gap = 10.0
    row_gap = 8.0

    cols = 2
    rows = 4
    per_page = cols * rows
    cell_w = (a4_w - 2 * margin_x - col_gap * (cols - 1)) / cols
    cell_h = (a4_h - margin_top - margin_bottom - row_gap * (rows - 1)) / rows

    total_cards = len(records)
    total_pages = max(1, math.ceil(total_cards / per_page))

    for page_idx in range(total_pages):
        page = doc.new_page(width=a4_w, height=a4_h)
        header_text = (
            f"Jay Swaminarayan  |  Vrindavan Yatra (8 Mar 2027) — Aadhaar Cards ({total_cards} Total)  |  "
            f"Page {page_idx + 1} of {total_pages}"
        )
        page.insert_text(
            pymupdf.Point(margin_x, 19),
            header_text,
            fontsize=8.5,
            fontname="helv",
            color=(0.14, 0.19, 0.34),
        )

        chunk = records[page_idx * per_page : (page_idx + 1) * per_page]
        for slot_idx, rec in enumerate(chunk):
            r = slot_idx // cols
            c = slot_idx % cols
            x0 = margin_x + c * (cell_w + col_gap)
            y0 = margin_top + r * (cell_h + row_gap)
            x1 = x0 + cell_w
            y1 = y0 + cell_h

            shape = page.new_shape()
            shape.draw_rect(pymupdf.Rect(x0, y0, x1, y1))
            shape.finish(color=(0.75, 0.72, 0.68), width=0.6, dashes="[3 3]")
            shape.commit()

            card_num = page_idx * per_page + slot_idx + 1
            guest_name = (rec.get("aadhaar_extracted_name") or rec.get("guest_name") or "").strip()
            fam_name = (rec.get("family_name") or "").strip()
            last4 = (rec.get("aadhaar_last4") or "").strip()
            label = f"#{card_num} {guest_name[:34]}"
            if last4:
                label += f" (XXXX-{last4})"
            sub_label = f"Family: {fam_name[:42]}"

            page.insert_text(
                pymupdf.Point(x0 + 5, y0 + 11),
                label,
                fontsize=7.2,
                fontname="hebo",
                color=(0.1, 0.1, 0.1),
            )
            page.insert_text(
                pymupdf.Point(x0 + 5, y0 + 20),
                sub_label,
                fontsize=6.2,
                fontname="helv",
                color=(0.4, 0.38, 0.35),
            )

            img_rect = pymupdf.Rect(x0 + 4, y0 + 23, x1 - 4, y1 - 4)
            raw_bytes = rec.get("file_data")
            if raw_bytes is None and fetch_bytes and rec.get("file_id"):
                raw_bytes = fetch_bytes(rec["file_id"])
            img_bytes = (
                _to_printable_image_bytes(
                    raw_bytes,
                    rec.get("content_type", ""),
                    rec.get("original_filename", ""),
                )
                if raw_bytes
                else None
            )
            del raw_bytes
            if img_bytes:
                page.insert_image(img_rect, stream=img_bytes, keep_proportion=True)
                del img_bytes
            else:
                page.insert_text(
                    pymupdf.Point(x0 + 12, y0 + 95),
                    "Preview unavailable for this file",
                    fontsize=8,
                    fontname="helv",
                    color=(0.6, 0.2, 0.2),
                )
        pymupdf.TOOLS.store_shrink(100)
        gc.collect()

    out_buf = doc.tobytes(deflate=True)
    doc.close()
    pymupdf.TOOLS.store_shrink(100)
    gc.collect()
    return out_buf
