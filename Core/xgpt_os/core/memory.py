from __future__ import annotations

import json
import uuid
from typing import Any

from xgpt_os.database import Database, utc_now
from xgpt_os.schemas import MemoryCreate


class MemoryManager:
    """Persistent memory is written only through explicit user-approved saves."""

    def __init__(self, database: Database):
        self.database = database

    @staticmethod
    def serialize(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "category": row["category"],
            "title": row["title"],
            "content": row["content"],
            "tags": json.loads(row["tags_json"]),
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def save(self, request: MemoryCreate) -> dict[str, Any]:
        now = utc_now()
        record = {
            "id": str(uuid.uuid4()),
            "category": request.category,
            "title": request.title,
            "content": request.content,
            "tags_json": json.dumps(request.tags, ensure_ascii=False),
            "source": "explicit_user_save",
            "created_at": now,
            "updated_at": now,
        }
        self.database.create_memory(record)
        self.database.add_audit(
            "user",
            "memory.save",
            "ALLOW",
            {"memory_id": record["id"], "category": request.category},
        )
        return {
            "id": record["id"],
            "category": record["category"],
            "title": record["title"],
            "content": record["content"],
            "tags": request.tags,
            "source": record["source"],
            "created_at": now,
            "updated_at": now,
        }

    def search(self, query: str = "", limit: int = 50) -> list[dict[str, Any]]:
        return [self.serialize(row) for row in self.database.search_memories(query, limit)]

    def delete(self, memory_id: str) -> bool:
        deleted = self.database.delete_memory(memory_id)
        self.database.add_audit(
            "user", "memory.delete", "ALLOW" if deleted else "NOT_FOUND", {"memory_id": memory_id}
        )
        return deleted

    def context_for(self, query: str, max_items: int = 4) -> list[dict[str, str]]:
        rows = self.database.search_memories(query, max_items)
        return [{"title": row["title"], "content": row["content"][:1_500]} for row in rows]
