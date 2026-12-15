"""TODO: Implement sop_store.py."""
"""Versioned SOP retrieval backed by ChromaDB (with in-memory fallback if chromadb is absent)."""
import re
from pathlib import Path
from src.models import SOPPolicy

try:
    import chromadb
except ImportError:
    chromadb = None


def _parse_sop_file(path: Path) -> SOPPolicy | None:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, flags=re.DOTALL)
    if not m:
        # Ignore non-SOP reference/documentation markdown files without YAML frontmatter.
        return None
    meta_block, body = m.group(1), m.group(2).strip()

    def _get(key: str, default: str = "") -> str:
        km = re.search(rf'^{key}:\s*"?([^"\n]+)"?\s*$', meta_block, flags=re.MULTILINE)
        return km.group(1).strip() if km else default

    sop_id = _get("sop_id")
    if not sop_id:
        return None

    return SOPPolicy(
        sop_id=sop_id,
        version=_get("version", "1.0"),
        status=_get("status", "ACTIVE"),  # type: ignore[arg-type]
        threshold_hours=int(_get("no_eta_escalation_threshold_hours", "4")),
        source_file=path.name,
        content=body,
    )


class SOPStore:
    def __init__(self, sop_dir: Path, chroma_path: Path):
        self.sop_dir = sop_dir
        self.chroma_path = chroma_path
        self._policies: list[SOPPolicy] = []
        self._client = None
        self._collection = None
        self.reload()

    def reload(self) -> None:
        parsed = [_parse_sop_file(p) for p in sorted(self.sop_dir.glob("*.md"))]
        self._policies = [p for p in parsed if p is not None]
        if chromadb is not None and self._policies:
            self._client = chromadb.PersistentClient(path=str(self.chroma_path))
            self._collection = self._client.get_or_create_collection("lab_delay_sops")
            valid_ids = {p.sop_id for p in self._policies}
            existing_ids = set(self._collection.get(include=[]).get("ids", []))
            stale_ids = list(existing_ids - valid_ids)
            if stale_ids:
                self._collection.delete(ids=stale_ids)
            self._collection.upsert(
                ids=[p.sop_id for p in self._policies],
                documents=[p.content for p in self._policies],
                metadatas=[
                    {
                        "sop_id": p.sop_id,
                        "version": p.version,
                        "status": p.status,
                        "threshold_hours": p.threshold_hours,
                        "source_file": p.source_file,
                    }
                    for p in self._policies
                ],
            )

    def close(self) -> None:
        self._client = None
        self._collection = None

    def get_policy(
        self, query: str = "lab report delay policy", version_override: str | None = None
    ) -> SOPPolicy:
        where_filter = (
            {"version": version_override}
            if version_override
            else {"status": "ACTIVE"}
        )

        if self._collection is not None:
            res = self._collection.query(
                query_texts=[query], n_results=1, where=where_filter
            )
            if res["ids"] and res["ids"][0]:
                meta = res["metadatas"][0][0]
                doc = res["documents"][0][0]
                return SOPPolicy(
                    sop_id=str(meta["sop_id"]),
                    version=str(meta["version"]),
                    status=str(meta["status"]),  # type: ignore[arg-type]
                    threshold_hours=int(meta["threshold_hours"]),
                    source_file=str(meta["source_file"]),
                    content=str(doc),
                )

        # Fallback if chromadb is unavailable in test env
        for p in self._policies:
            if version_override and p.version == version_override:
                return p
            if not version_override and p.status == "ACTIVE":
                return p
        raise RuntimeError(f"No matching SOP found for filter={where_filter}")