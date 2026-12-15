"""Runtime configuration (configurable Asia/Kolkata clock, Ollama, ChromaDB, SQLite)."""
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Kolkata")
ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SOP_DIR = DATA_DIR / "sops"

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
SQLITE_PATH = Path(os.getenv("SQLITE_PATH", str(DATA_DIR / "assistant.db")))
MOCK_JSON_PATH = Path(os.getenv("MOCK_JSON_PATH", str(DATA_DIR / "mock_crm_data.json")))
CHROMA_PATH = Path(os.getenv("CHROMA_PATH", str(ROOT_DIR / "chroma_db")))


def get_now(clock_override: str | None = None) -> datetime:
    raw = clock_override or os.getenv("CLOCK_NOW")
    if raw:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=TZ)
    return datetime.now(TZ)