import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.getenv("DB_PATH", str(DATA_DIR / "vrindavan.db")))
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", str(DATA_DIR / "uploads")))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

GOOGLE_SHEET_ID = os.getenv(
    "GOOGLE_SHEET_ID", "1xQjSp8HO5EAPAXoDmxSoNkiWaZ8Tr791rcDrCh10oMo"
).strip()
GOOGLE_SHEET_GID = os.getenv("GOOGLE_SHEET_GID", "0").strip()
GOOGLE_SERVICE_ACCOUNT_JSON = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash").strip()

EVENT_TITLE = os.getenv("EVENT_TITLE", "Vrindavan Yatra — Bhani's Wedding")
EVENT_DATE = os.getenv("EVENT_DATE", "8th March 2027")
ONLY_TRAIN_GUESTS = os.getenv("ONLY_TRAIN_GUESTS", "true").strip().lower() in ("1", "true", "yes")
