from __future__ import annotations

import json
import re
import uuid
from typing import Any

from xgpt_os.database import Database, utc_now
from xgpt_os.schemas import MemoryCreate
from xgpt_os.security import contains_secret

CORE_CONTEXT_TAG = "core:context"

# Memory write rejection uses the canonical Core secret detector, so a key that
# is redacted in logs can never be stored verbatim. Card/long-id detection is
# memory-specific and stays here.
_CARD_OR_LONG_ID = re.compile(r"\b\d{13,19}\b")


class ReservedMemoryError(ValueError):
    """Raised when a reserved Core context tag is used outside its safe tier."""


class SensitiveDataError(ValueError):
    """Raised when content looks like a secret or credential."""


class MemoryManager:
    """Persistent memory is written only through explicit user-approved saves."""

    def __init__(self, database: Database):
        self.database = database

    @staticmethod
    def normalize_persian(text: str) -> str:
        """Normalize Persian/Arabic variants for matching and storage keys."""
        if not text:
            return ""
        result = text
        # Arabic Yeh/Kaf -> Persian
        result = result.replace("ي", "ی").replace("ك", "ک")
        # Arabic digits -> Persian
        arabic_digits = "٠١٢٣٤٥٦٧٨٩"
        persian_digits = "۰۱۲۳۴۵۶۷۸۹"
        for a, p in zip(arabic_digits, persian_digits):
            result = result.replace(a, p)
        # Latin digits stay as-is (handled separately if needed)
        # ZWNJ -> space
        result = result.replace("\u200c", " ")
        # Collapse whitespace
        result = re.sub(r"\s+", " ", result).strip()
        # NFKC
        import unicodedata

        result = unicodedata.normalize("NFKC", result)
        return result

    @staticmethod
    def classify_sensitivity(content: str) -> str:
        text = content or ""
        if contains_secret(text) or _CARD_OR_LONG_ID.search(text):
            return "secret"
        # Heuristic: sensitive personal info keywords
        lowered = (content or "").lower()
        sensitive_markers = ("آدرس", "شماره ملی", "کد ملی", "تلفن", "موبایل", "پاسپورت")
        if any(marker in lowered for marker in sensitive_markers):
            return "sensitive"
        return "normal"

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        normalized = MemoryManager.normalize_persian(text)
        normalized = re.sub(r"[^\w\s\u0600-\u06FF]", " ", normalized)
        tokens = [t for t in normalized.split() if len(t) >= 2]
        return tokens

    @staticmethod
    def serialize(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "category": row["category"],
            "title": row["title"],
            "content": row["content"],
            "tags": json.loads(row["tags_json"]) if row["tags_json"] else [],
            "source": row["source"],
            "confidence": row["confidence"],
            "kind": row["kind"],
            "state": row["state"] if "state" in row.keys() else "active",
            "sensitivity": row["sensitivity"] if "sensitivity" in row.keys() else "normal",
            "version": row["version"] if "version" in row.keys() else 1,
            "supersedes_id": row["supersedes_id"] if "supersedes_id" in row.keys() else None,
            "source_mission_id": row["source_mission_id"] if "source_mission_id" in row.keys() else None,
            "consent_actor": row["consent_actor"] if "consent_actor" in row.keys() else "user",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _reject_secret(self, content: str) -> None:
        if self.classify_sensitivity(content) == "secret":
            raise SensitiveDataError("content appears to contain a secret or credential")

    def save(self, request: MemoryCreate, *, source_mission_id: str | None = None, consent_actor: str = "user") -> dict[str, Any]:
        if CORE_CONTEXT_TAG in (request.tags or []):
            raise ReservedMemoryError(f"{CORE_CONTEXT_TAG} is reserved for Core-owned context")
        self._reject_secret(request.content)
        self._reject_secret(request.title)
        sensitivity = self.classify_sensitivity(request.content + " " + request.title)
        now = utc_now()
        record = {
            "id": str(uuid.uuid4()),
            "category": request.category,
            "title": request.title,
            "content": request.content,
            "tags_json": json.dumps(request.tags, ensure_ascii=False),
            "source": "explicit_user_save",
            "confidence": request.confidence,
            "kind": request.kind,
            "state": "active",
            "sensitivity": sensitivity,
            "version": 1,
            "supersedes_id": None,
            "source_mission_id": source_mission_id,
            "consent_actor": consent_actor,
            "updated_by": consent_actor,
            "created_at": now,
            "updated_at": now,
        }
        self.database.create_memory(record)
        self.database.create_memory_version(
            {
                "memory_id": record["id"],
                "version": 1,
                "category": record["category"],
                "title": record["title"],
                "content": record["content"],
                "tags_json": record["tags_json"],
                "confidence": record["confidence"],
                "kind": record["kind"],
                "state": record["state"],
                "sensitivity": record["sensitivity"],
                "change_type": "create",
                "changed_at": now,
                "changed_by": consent_actor,
            }
        )
        self.database.add_audit(
            consent_actor,
            "memory.save",
            "ALLOW",
            {"memory_id": record["id"], "category": record["category"], "version": 1},
        )
        return self.serialize(
            # rebuild a row-like dict
            _RowProxy(record)
        )

    def find_duplicates(self, title: str, content: str, tags: list[str] | None = None, threshold: float = 0.6) -> list[dict[str, Any]]:
        tags = tags or []
        candidates = []
        for item in self.search("", limit=50):
            if item.get("state") not in (None, "active"):
                continue
            score = self._similarity(title, content, tags, item)
            if score >= threshold:
                candidates.append({**item, "similarity": round(score, 3)})
        candidates.sort(key=lambda x: x["similarity"], reverse=True)
        return candidates

    def _similarity(self, title: str, content: str, tags: list[str], item: dict[str, Any]) -> float:
        t1 = set(self._tokenize(title + " " + content))
        t2 = set(self._tokenize(item.get("title", "") + " " + item.get("content", "")))
        if not t1 or not t2:
            return 0.0
        overlap = len(t1 & t2) / max(len(t1), len(t2))
        tag_overlap = 0.0
        item_tags = item.get("tags") or []
        if tags and item_tags:
            tag_overlap = len(set(tags) & set(item_tags)) / max(len(tags), len(item_tags))
        return 0.7 * overlap + 0.3 * tag_overlap

    def update(self, memory_id: str, patch: dict[str, Any], *, updated_by: str = "user") -> dict[str, Any] | None:
        rows = self.database.search_memories("", 50)
        existing_row = None
        for row in rows:
            if row["id"] == memory_id:
                existing_row = row
                break
        if existing_row is None:
            return None
        existing = self.serialize(existing_row)
        if existing.get("state") != "active":
            return None
        new_title = patch.get("title", existing["title"])
        new_content = patch.get("content", existing["content"])
        new_category = patch.get("category", existing["category"])
        new_tags = patch.get("tags", existing["tags"])
        new_confidence = patch.get("confidence", existing["confidence"])
        new_kind = patch.get("kind", existing["kind"])
        self._reject_secret(new_content)
        self._reject_secret(new_title)
        sensitivity = self.classify_sensitivity(new_content + " " + new_title)
        now = utc_now()
        new_version = int(existing.get("version") or 1) + 1
        # record old version
        self.database.create_memory_version(
            {
                "memory_id": memory_id,
                "version": existing.get("version") or 1,
                "category": existing["category"],
                "title": existing["title"],
                "content": existing["content"],
                "tags_json": json.dumps(existing["tags"], ensure_ascii=False),
                "confidence": existing["confidence"],
                "kind": existing["kind"],
                "state": existing.get("state", "active"),
                "sensitivity": existing.get("sensitivity", "normal"),
                "change_type": "update",
                "changed_at": now,
                "changed_by": updated_by,
            }
        )
        record = {
            "id": memory_id,
            "category": new_category,
            "title": new_title,
            "content": new_content,
            "tags_json": json.dumps(new_tags, ensure_ascii=False),
            "source": existing["source"],
            "confidence": new_confidence,
            "kind": new_kind,
            "state": "active",
            "sensitivity": sensitivity,
            "version": new_version,
            "supersedes_id": memory_id,
            "source_mission_id": existing.get("source_mission_id"),
            "consent_actor": existing.get("consent_actor", "user"),
            "updated_by": updated_by,
            "created_at": existing.get("created_at", now),
            "updated_at": now,
        }
        ok = self.database.update_memory(memory_id, record)
        if not ok:
            return None
        self.database.add_audit(
            updated_by,
            "memory.update",
            "ALLOW",
            {"memory_id": memory_id, "version": new_version},
        )
        return self.serialize(_RowProxy(record))

    def soft_delete(self, memory_id: str, *, deleted_by: str = "user") -> bool:
        now = utc_now()
        # record version
        rows = self.database.search_memories("", 50)
        existing = None
        for row in rows:
            if row["id"] == memory_id:
                existing = self.serialize(row)
                break
        if existing is not None:
            self.database.create_memory_version(
                {
                    "memory_id": memory_id,
                    "version": existing.get("version") or 1,
                    "category": existing["category"],
                    "title": existing["title"],
                    "content": existing["content"],
                    "tags_json": json.dumps(existing["tags"], ensure_ascii=False),
                    "confidence": existing["confidence"],
                    "kind": existing["kind"],
                    "state": "deleted",
                    "sensitivity": existing.get("sensitivity", "normal"),
                    "change_type": "soft_delete",
                    "changed_at": now,
                    "changed_by": deleted_by,
                }
            )
        ok = self.database.soft_delete_memory(memory_id, now, deleted_by)
        if ok:
            self.database.add_audit(deleted_by, "memory.delete", "ALLOW", {"memory_id": memory_id, "soft": True})
        return ok

    def restore(self, memory_id: str, *, restored_by: str = "user") -> bool:
        now = utc_now()
        ok = self.database.restore_memory(memory_id, now, restored_by)
        if ok:
            self.database.add_audit(restored_by, "memory.restore", "ALLOW", {"memory_id": memory_id})
        return ok

    def versions(self, memory_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.database.list_memory_versions(memory_id)]

    def search(self, query: str = "", limit: int = 50) -> list[dict[str, Any]]:
        rows = self.database.search_memories("", 50)
        items = [self.serialize(row) for row in rows]
        # only active by default
        items = [it for it in items if it.get("state", "active") == "active"]
        if not query or not query.strip():
            items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
            return items[:limit]
        qnorm = self.normalize_persian(query)
        qtokens = set(self._tokenize(qnorm))
        scored = []
        for item in items:
            score = self._score(item, qnorm, qtokens)
            if score > 0:
                scored.append((score, item))
        scored.sort(key=lambda x: (-x[0], x[1].get("updated_at", "")), reverse=False)
        # sort by score desc then updated_at desc
        scored.sort(key=lambda x: x[1].get("updated_at", ""), reverse=True)
        scored.sort(key=lambda x: x[0], reverse=True)
        return [it for _, it in scored[:limit]]

    def _score(self, item: dict[str, Any], qnorm: str, qtokens: set[str]) -> float:
        title = self.normalize_persian(item.get("title", ""))
        content = self.normalize_persian(item.get("content", ""))
        tags = [self.normalize_persian(t) for t in (item.get("tags") or [])]
        category = self.normalize_persian(item.get("category", ""))
        score = 0.0
        if qnorm and qnorm in title:
            score += 5.0
        if qnorm and qnorm in content:
            score += 5.0
        item_tokens = set(self._tokenize(title + " " + content))
        overlap = len(qtokens & item_tokens)
        score += 2.0 * overlap
        for tag in tags:
            if tag in qtokens or tag in qnorm:
                score += 2.0
        if category and (category in qtokens or category in qnorm):
            score += 3.0
        # recency secondary (handled in sort, not score)
        return score

    def delete(self, memory_id: str) -> bool:
        # hard delete (explicit)
        deleted = self.database.delete_memory(memory_id)
        self.database.add_audit(
            "user", "memory.delete", "ALLOW" if deleted else "NOT_FOUND", {"memory_id": memory_id, "hard": True}
        )
        return deleted

    def _detect_conflicts(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Flag same-category active memories that appear to assert different values."""
        conflicts: list[dict[str, Any]] = []
        for i, first in enumerate(items):
            for second in items[i + 1 :]:
                if first.get("category") != second.get("category"):
                    continue
                if first.get("category") not in ("preference", "workflow", "project"):
                    continue
                ta = set(self._tokenize(first.get("title", "") + " " + first.get("content", "")))
                tb = set(self._tokenize(second.get("title", "") + " " + second.get("content", "")))
                if not ta or not tb:
                    continue
                overlap = len(ta & tb) / min(len(ta), len(tb))
                if overlap >= 0.5 and first.get("content") != second.get("content"):
                    conflicts.append(
                        {
                            "a": first.get("id"),
                            "b": second.get("id"),
                            "a_updated": first.get("updated_at"),
                            "b_updated": second.get("updated_at"),
                            "reason": "same-category active memories with different content",
                        }
                    )
        return conflicts

    def retrieve_detailed(
        self, query: str, max_items: int = 4, max_chars: int = 1500
    ) -> dict[str, Any]:
        """Canonical Phase 2 retrieval: ranked active memories + provenance."""
        import time

        started = time.perf_counter()
        rows = self.database.search_memories("", 50)
        items = [self.serialize(row) for row in rows]
        items = [it for it in items if it.get("state", "active") == "active"]
        qnorm = self.normalize_persian(query)
        qtokens = set(self._tokenize(qnorm))

        def is_core(item: dict[str, Any]) -> bool:
            return CORE_CONTEXT_TAG in (item.get("tags") or [])

        scored = [(self._score(it, qnorm, qtokens), it) for it in items]
        scored.sort(key=lambda x: x[1].get("updated_at", ""), reverse=True)
        scored.sort(key=lambda x: (1 if is_core(x[1]) else 0), reverse=True)
        scored.sort(key=lambda x: x[0], reverse=True)
        # Only items with some relevance when a query is present; empty query
        # returns the most recent active memories (bounded, never filler-only).
        top = [(score, it) for score, it in scored[:max_items]]
        if qtokens:
            top = [(score, it) for score, it in top if score > 0]
        prompt_items: list[dict[str, str]] = []
        ids: list[str] = []
        scores: list[float] = []
        context_chars = 0
        for score, item in top:
            tags = item.get("tags") or []
            label = (
                f"[{CORE_CONTEXT_TAG}] {item['title']}"
                if CORE_CONTEXT_TAG in tags
                else str(item["title"])
            )
            content = str(item["content"])[:max_chars]
            prompt_items.append({"title": label, "content": content})
            ids.append(str(item["id"]))
            scores.append(round(score, 3))
            context_chars += len(label) + len(content)
        conflicts = self._detect_conflicts([item for _, item in top])
        return {
            "prompt_items": prompt_items,
            "ids": ids,
            "scores": scores,
            "conflicts": conflicts,
            "context_chars": context_chars,
            "duration_ms": round((time.perf_counter() - started) * 1000, 3),
            "enabled": True,
        }

    def context_for(self, query: str, max_items: int = 4, max_chars: int = 1500) -> list[dict[str, str]]:
        rows = self.database.search_memories("", 50)
        items = [self.serialize(row) for row in rows]
        items = [it for it in items if it.get("state", "active") == "active"]
        # score
        qnorm = self.normalize_persian(query)
        qtokens = set(self._tokenize(qnorm))
        def is_core(item: dict[str, Any]) -> bool:
            return CORE_CONTEXT_TAG in (item.get("tags") or [])

        scored = [(self._score(it, qnorm, qtokens), it) for it in items]
        # score desc, then core-context first, then updated_at desc
        scored.sort(key=lambda x: x[1].get("updated_at", ""), reverse=True)
        scored.sort(key=lambda x: (1 if is_core(x[1]) else 0), reverse=True)
        scored.sort(key=lambda x: x[0], reverse=True)
        top = [it for _, it in scored[:max_items]]
        result = []
        for item in top:
            title = str(item["title"])
            tags = item.get("tags") or []
            if CORE_CONTEXT_TAG in tags:
                label = f"[{CORE_CONTEXT_TAG}] {title}"
            else:
                label = title
            result.append(
                {
                    "title": label,
                    "content": str(item["content"])[:max_chars],
                }
            )
        return result


class _RowProxy:
    """Minimal row-like object for serialize() after writes."""

    def __init__(self, record: dict[str, Any]):
        self._record = record
        # map keys
        self._keys = set(record.keys())
        # tags_json handling
        if "tags_json" not in self._record and "tags" in self._record:
            self._record["tags_json"] = json.dumps(self._record["tags"], ensure_ascii=False)

    def __getitem__(self, key: str) -> Any:
        if key == "tags_json":
            return self._record.get("tags_json", "[]")
        if key in ("state", "sensitivity", "version", "supersedes_id", "source_mission_id", "consent_actor", "updated_by", "confidence", "kind"):
            return self._record.get(key)
        return self._record[key]

    def keys(self) -> list[str]:
        return list(self._record.keys()) + ["tags_json"]


def register_memory_actions(gateway, memory_manager, knowledge_graph=None):
    """Register typed memory actions through the canonical ExecutionGateway."""
    from xgpt_os.core.policy import ActionSpec, RiskLevel
    from xgpt_os.schemas import MemoryCreate

    def _validate_save(params):
        return {
            "category": params.get("category", "note"),
            "title": str(params.get("title", "")).strip()[:160],
            "content": str(params.get("content", "")).strip()[:12000],
            "tags": params.get("tags") or [],
            "confidence": float(params.get("confidence", 0.8)),
            "kind": params.get("kind", "user"),
        }

    def _save_handler(params):
        req = MemoryCreate(
            category=params["category"],
            title=params["title"],
            content=params["content"],
            tags=params["tags"],
            confidence=params["confidence"],
            kind=params["kind"],
        )
        item = memory_manager.save(req)
        # best-effort KG refresh
        if knowledge_graph is not None:
            try:
                knowledge_graph.ensure_built()
            except Exception:
                pass
        return {"saved": True, "item": item}

    def _validate_update(params):
        return {
            "memory_id": str(params.get("memory_id", "")).strip(),
            "patch": params.get("patch") or {},
        }

    def _update_handler(params):
        item = memory_manager.update(params["memory_id"], params["patch"])
        if item is None:
            raise ValueError("memory not found or not active")
        if knowledge_graph is not None:
            try:
                knowledge_graph.ensure_built()
            except Exception:
                pass
        return {"updated": True, "item": item}

    def _validate_delete(params):
        return {
            "memory_id": str(params.get("memory_id", "")).strip(),
            "hard": bool(params.get("hard", False)),
        }

    def _delete_handler(params):
        mid = params["memory_id"]
        if params["hard"]:
            ok = memory_manager.delete(mid)
        else:
            ok = memory_manager.soft_delete(mid)
        if knowledge_graph is not None:
            try:
                knowledge_graph.ensure_built()
            except Exception:
                pass
        if not ok:
            raise ValueError("memory not found")
        return {"deleted": True, "memory_id": mid, "hard": params["hard"]}

    def _validate_restore(params):
        return {"memory_id": str(params.get("memory_id", "")).strip()}

    def _restore_handler(params):
        mid = params["memory_id"]
        if not mid:
            raise ValueError("memory_id is required")
        ok = memory_manager.restore(mid)
        if knowledge_graph is not None:
            try:
                knowledge_graph.ensure_built()
            except Exception:
                pass
        if not ok:
            raise ValueError("memory not found or not deleted")
        return {"restored": True, "memory_id": mid}

    gateway.register(ActionSpec(id="memory.save", description="ذخیرهٔ حافظهٔ پایدار", risk=RiskLevel.MEDIUM, validate=_validate_save, handler=_save_handler, model_callable=False))
    gateway.register(ActionSpec(id="memory.update", description="به‌روزرسانی حافظهٔ پایدار", risk=RiskLevel.MEDIUM, validate=_validate_update, handler=_update_handler, model_callable=False))
    gateway.register(ActionSpec(id="memory.delete", description="حذف حافظهٔ پایدار", risk=RiskLevel.MEDIUM, validate=_validate_delete, handler=_delete_handler, model_callable=False))
    gateway.register(ActionSpec(id="memory.restore", description="بازگردانی حافظهٔ حذف‌شده", risk=RiskLevel.MEDIUM, validate=_validate_restore, handler=_restore_handler, model_callable=False))
    return
