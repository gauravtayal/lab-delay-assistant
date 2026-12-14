"""Runtime configuration (configurable Asia/Kolkata clock, Ollama, ChromaDB, SQLite)."""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Kolkata")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:1b")
SQLITE_PATH = os.getenv("SQLITE_PATH", "data/assistant.db")
CHROMA_PATH = os.getenv("CHROMA_PATH", "chroma_db")

def get_now() -> datetime:
    override = os.getenv("CLOCK_NOW")
    if override:
        return datetime.fromisoformat(override)
    return datetime.now(TZ)
