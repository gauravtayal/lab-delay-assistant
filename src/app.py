"""TODO: Implement app.py."""
"""FastAPI backend entrypoint (no frontend required; Swagger UI at /docs)."""
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException

from data.seed_sqlite import seed_database
from src.config import CHROMA_PATH, MOCK_JSON_PATH, SOP_DIR, SQLITE_PATH
from src.crm_client import MockCRMClient
from src.llm_client import OllamaLLMClient
from src.models import AssistantRequest, AssistantResponse
from src.orchestrator import LabDelayAssistant
from src.persistence import SQLiteStore
from src.sop_store import SOPStore
import uuid
from pydantic import BaseModel

class CustomerQuery(BaseModel):
    customer_id: str
    query: str
    booking_id: str | None = None


def build_assistant() -> tuple[SQLiteStore, LabDelayAssistant]:
    if not SQLITE_PATH.exists():
        seed_database(json_path=MOCK_JSON_PATH, db_path=SQLITE_PATH)
    store = SQLiteStore(SQLITE_PATH)
    crm = MockCRMClient(store)
    sop_store = SOPStore(SOP_DIR, CHROMA_PATH)
    llm = OllamaLLMClient()
    return store, LabDelayAssistant(store, crm, sop_store, llm)


@asynccontextmanager
async def lifespan(app: FastAPI):
    store, assistant = build_assistant()
    app.state.store = store
    app.state.assistant = assistant
    try:
        yield
    finally:
        assistant.sop_store.close()


app = FastAPI(
    title="Healthians Lab Report Delay & Recovery Assistant",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/v1/assistant/handle", response_model=AssistantResponse)
def handle_message(req: AssistantRequest) -> AssistantResponse:
    return app.state.assistant.handle(req)


@app.get("/v1/tickets/{ticket_id}")
def get_ticket(ticket_id: str) -> dict:
    t = app.state.store.get_ticket_by_id(ticket_id)
    if not t:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return t.model_dump()


@app.get("/v1/audit-logs/{request_id}")
def get_audit_logs(request_id: str) -> list[dict]:
    return app.state.store.get_audit_logs(request_id)

@app.post("/v1/customer/query", response_model=AssistantResponse)
def customer_query(payload: CustomerQuery) -> AssistantResponse:
    req = AssistantRequest(
        request_id=f"req-{uuid.uuid4().hex[:10]}",
        trusted_caller_id=payload.customer_id,
        message=payload.query,
        booking_id=payload.booking_id,
    )
    return app.state.assistant.handle(req)    