"""Deterministic, evidence-backed project knowledge graph.

This module reads allowlisted local files plus existing audit/memory evidence.
It never calls a model, executes project code, follows dynamic imports, or
records raw command/environment output. All derived data is bounded and stored
in Core's SQLite database; API responses add another independent bound.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import posixpath
import re
import threading
from pathlib import Path
from typing import Any

from xgpt_os.database import Database, utc_now
from xgpt_os.security import redact_secrets

MAX_FILES = 600
MAX_SYMBOLS = 1500
MAX_SNIPPET = 400
MAX_RESPONSE = 50
MAX_FILE_BYTES = 200_000
MAX_DECISIONS = 20
MAX_MEMORIES = 50
MAX_EDGES = 5_000

ROOTS = (
    "Core/xgpt_os",
    "Core/tests",
    "Core/frontend/src",
    "Core/docs",
    "Installer.py",
    "request.py",
)
SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "dist",
        "build",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".idea",
        ".vscode",
    }
)
INDEXABLE_SUFFIXES = frozenset({".py", ".ts", ".tsx", ".md"})
FORBIDDEN_NAME = re.compile(
    r"(?i)(\.env(?:[._-]|$)|credential|secret|passwd|password|private[_-]?key|"
    r"id_rsa|\.pem$|\.key$|\.db$|\.sqlite3?$)"
)
DECISION_ACTIONS = ("mission.autopilot", "diagnostics.repair", "memory.", "selfcheck", "capability.")
SAFE_DECISION_FIELDS = (
    "reason",
    "action",
    "capability_id",
    "repair_id",
    "state",
    "decision",
    "category",
    "memory_id",
    "retry_in_seconds",
)
SECRET_PATTERNS = (
    re.compile(
        r"(?i)\b(?:api[_-]?key|secret|token|password|passwd|authorization|bearer)\b"
        r"\s*[:=]\s*[^\s,;]+"
    ),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{8,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
)
_TS_DEF = re.compile(
    r"^[ \t]*(?:export[ \t]+)?(?:default[ \t]+)?(?:async[ \t]+)?"
    r"(?:function|class|const|let|interface|type|enum)[ \t]+([A-Za-z_$][\w$]*)",
    re.M,
)
_TS_IMPORT = re.compile(r"(?:from|import)\s*['\"](\.[^'\"]+)['\"]")
_WORD = re.compile(r"[^\W_]+(?:[_-][^\W_]+)*", re.UNICODE)


def _snippet(text: object, limit: int = MAX_SNIPPET) -> str:
    """Flatten and bound text so no raw file or evidence blob is leaked."""

    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    return flat[: max(0, limit - 1)] + "…"


def _redact(text: object) -> str:
    # Compose with the canonical Core redactor first (gsk_/AIza/JSON-quoted
    # keys, bearer headers, provider env values), then apply the knowledge
    # label-style patterns on top — one leak path is one less leak path.
    value = redact_secrets(str(text or ""))
    for pattern in SECRET_PATTERNS:
        value = pattern.sub("[REDACTED]", value)
    return value[:4_000]


def _safe_snippet(text: object, limit: int = MAX_SNIPPET) -> str:
    return _snippet(_redact(text), limit)


def _terms(query: str) -> list[str]:
    seen: list[str] = []
    for raw in _WORD.findall(query.lower()[:200]):
        if len(raw) < 2 or raw in seen:
            continue
        seen.append(raw)
        if len(seen) == 8:
            break
    return seen


def _word_score(field: str, term: str) -> float:
    if not field or not term:
        return 0.0
    if field == term:
        return 1.0
    if re.search(rf"\b{re.escape(term)}", field):
        return 0.7
    if term in field:
        return 0.4
    return 0.0


class KnowledgeGraph:
    """Builds a bounded graph snapshot and exposes ranked, truthful search."""

    def __init__(self, database: Database, project_root: Path | None = None):
        self.database = database
        self.project_root = (project_root or Path(__file__).resolve().parents[3]).resolve()
        self._lock = threading.Lock()
        self._nodes: list[dict[str, Any]] | None = None
        self._edges: list[dict[str, Any]] | None = None
        self._built_at: str | None = None
        self._fingerprint: str = ""

    def _source_fingerprint(self) -> str:
        """Hash bounded file metadata plus Core evidence identity, not content."""

        entries: list[str] = []
        for path in self._source_files():
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append(
                f"{self._relative(path, self.project_root)}:{stat.st_size}:{stat.st_mtime_ns}"
            )
        audit = self.database.list_audit(120)
        memories = [
            row for row in self.database.search_memories("", MAX_MEMORIES)
            if ("state" not in row.keys() or row["state"] == "active")
        ]
        evidence = (
            f"audit:{len(audit)}:{audit[0]['id'] if audit else 0}:"
            f"memory:{len(memories)}:{memories[0]['id'] if memories else ''}"
        )
        payload = "|".join(entries) + "|" + evidence
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    # --------------------------------------------------------------- lifecycle
    def ensure_built(self) -> None:
        """Build once, or rebuild when bounded local evidence changed."""

        with self._lock:
            current = self._source_fingerprint()
            stored = self.database.knowledge_meta_value("fingerprint") or ""
            built_at = self.database.knowledge_built_at()
            if (
                self._nodes is not None
                and self._fingerprint == current
                and stored == current
                and built_at is not None
            ):
                return
            if built_at is not None and stored == current:
                self._nodes = [self._public_node(row) for row in self.database.knowledge_nodes()]
                self._edges = [self._public_edge(row) for row in self.database.knowledge_edges()]
                self._built_at = built_at
                self._fingerprint = current
                return
        self.build()

    def build(self) -> dict[str, Any]:
        """Rebuild from allowlisted files and existing Core evidence."""

        with self._lock:
            built_at = utc_now()
            fingerprint = self._source_fingerprint()
            nodes: dict[str, dict[str, Any]] = {}
            edges: dict[tuple[str, str, str], dict[str, Any]] = {}
            files: dict[str, dict[str, Any]] = {}
            symbols: list[dict[str, Any]] = []
            tests: list[dict[str, Any]] = []
            memory_ids: set[str] = set()

            self._scan_sources(nodes, edges, files, symbols, tests, built_at)
            self._add_decisions(nodes, edges, built_at)
            memory_ids = self._add_memories(nodes, edges, files, symbols, built_at)
            self._add_decision_memory_edges(edges, nodes, memory_ids)

            node_list = list(nodes.values())
            edge_list = list(edges.values())
            self.database.replace_knowledge_graph(node_list, edge_list, built_at, fingerprint)
            self._nodes = [self._public_node(node) for node in node_list]
            self._edges = [self._public_edge(edge) for edge in edge_list]
            self._built_at = built_at
            self._fingerprint = fingerprint
            return self._summarize(self._nodes, self._edges)

    def summary(self) -> dict[str, Any]:
        return self._summarize(*self._rows())

    def _summarize(
        self, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]
    ) -> dict[str, Any]:
        kinds: dict[str, int] = {}
        relations: dict[str, int] = {}
        for node in nodes:
            kinds[node["kind"]] = kinds.get(node["kind"], 0) + 1
        for edge in edges:
            relations[edge["relation"]] = relations.get(edge["relation"], 0) + 1
        return {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "kinds": kinds,
            "relations": relations,
            "built_at": self._built_at,
            "roots": list(ROOTS),
            "source": "local files + Core audit/memory evidence",
        }

    # ----------------------------------------------------------------- storage
    def _rows(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        with self._lock:
            if self._nodes is None or self._edges is None:
                self._nodes = [self._public_node(row) for row in self.database.knowledge_nodes()]
                self._edges = [self._public_edge(row) for row in self.database.knowledge_edges()]
                self._built_at = self.database.knowledge_built_at()
                self._fingerprint = self.database.knowledge_meta_value("fingerprint") or ""
            return self._nodes, self._edges

    @staticmethod
    def _public_node(row: Any) -> dict[str, Any]:
        try:
            tags = json.loads(row["tags_json"])
            evidence = json.loads(row["evidence_json"])
        except (TypeError, ValueError):
            tags, evidence = [], {}
        return {
            "id": row["id"],
            "kind": row["kind"],
            "title": row["title"],
            "path": row["path"],
            "summary": row["summary"],
            "tags": tags if isinstance(tags, list) else [],
            "evidence": evidence if isinstance(evidence, dict) else {},
        }

    @staticmethod
    def _public_edge(row: Any) -> dict[str, Any]:
        try:
            evidence = json.loads(row["evidence_json"])
        except (TypeError, ValueError):
            evidence = {}
        return {
            "source": row["source_id"],
            "relation": row["relation"],
            "target": row["target_id"],
            "evidence": evidence if isinstance(evidence, dict) else {},
        }

    @staticmethod
    def _node(
        node_id: str,
        kind: str,
        title: str,
        path: str = "",
        summary: str = "",
        tags: tuple[str, ...] = (),
        evidence: dict[str, Any] | None = None,
        built_at: str = "",
    ) -> dict[str, Any]:
        return {
            "id": node_id,
            "kind": kind,
            "title": _safe_snippet(title, 180),
            "path": path[:300],
            "summary": _safe_snippet(summary, MAX_SNIPPET),
            "tags_json": json.dumps(list(tags)[:10], ensure_ascii=False),
            "evidence_json": json.dumps(evidence or {}, ensure_ascii=False),
            "updated_at": built_at,
        }

    @staticmethod
    def _add_edge(
        edges: dict[tuple[str, str, str], dict[str, Any]],
        nodes: dict[str, dict[str, Any]],
        source: str,
        relation: str,
        target: str,
        evidence: dict[str, Any],
    ) -> None:
        if source == target or source not in nodes or target not in nodes:
            return
        key = (source, relation, target)
        if key in edges or len(edges) >= MAX_EDGES:
            return
        edges[key] = {
            "source_id": source,
            "relation": relation,
            "target_id": target,
            "evidence_json": json.dumps(evidence, ensure_ascii=False),
        }

    # ------------------------------------------------------------- file scanning
    def _source_files(self) -> list[Path]:
        found: list[Path] = []
        seen: set[Path] = set()

        def consider(path: Path) -> None:
            if len(found) >= MAX_FILES or path in seen:
                return
            if path.suffix.lower() not in INDEXABLE_SUFFIXES:
                return
            try:
                if not path.resolve().is_relative_to(self.project_root):
                    return
                rel = path.resolve().relative_to(self.project_root).as_posix()
            except (OSError, ValueError):
                return
            if FORBIDDEN_NAME.search(rel):
                return
            seen.add(path)
            found.append(path)

        for name in ROOTS:
            if len(found) >= MAX_FILES:
                break
            root = self.project_root / name
            if root.is_file():
                consider(root)
            elif root.is_dir():
                for current, dirs, names in os.walk(root, followlinks=False):
                    dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
                    for filename in sorted(names):
                        consider(Path(current) / filename)
                        if len(found) >= MAX_FILES:
                            break
        return found

    def _read_source(self, path: Path) -> str | None:
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                return None
            raw = path.read_bytes()
        except OSError:
            return None
        if b"\x00" in raw:
            return None
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None

    @staticmethod
    def _relative(path: Path, root: Path) -> str:
        try:
            return path.resolve().relative_to(root).as_posix()
        except (OSError, ValueError):
            return path.name[:300]

    def _scan_sources(
        self,
        nodes: dict[str, dict[str, Any]],
        edges: dict[tuple[str, str, str], dict[str, Any]],
        files: dict[str, dict[str, Any]],
        symbols: list[dict[str, Any]],
        tests: list[dict[str, Any]],
        built_at: str,
    ) -> None:
        for path in self._source_files():
            text = self._read_source(path)
            if text is None:
                continue
            rel = self._relative(path, self.project_root)
            file_id = f"file:{rel}"
            if file_id in nodes:
                continue
            extractor = "ast" if path.suffix == ".py" else "regex" if path.suffix in {".ts", ".tsx"} else "local-file"
            files[rel] = {"id": file_id, "text": text, "extractor": extractor}
            if path.suffix == ".py":
                self._scan_python(rel, text, nodes, edges, files, symbols, tests, built_at)
            elif path.suffix in {".ts", ".tsx"}:
                self._scan_typescript(rel, text, nodes, edges, files, symbols, tests, built_at)
            else:
                heading = next(
                    (line.lstrip("# ").strip() for line in text.splitlines() if line.strip()),
                    rel,
                )
                nodes[file_id] = self._node(
                    file_id, "file", heading or Path(rel).name, rel, text[:MAX_SNIPPET],
                    ("docs", "markdown"), {"extractor": "local-file"}, built_at,
                )
        self._add_import_edges(nodes, edges, files)
        self._add_test_edges(nodes, edges, tests, symbols)

    def _scan_python(
        self,
        rel: str,
        text: str,
        nodes: dict[str, dict[str, Any]],
        edges: dict[tuple[str, str, str], dict[str, Any]],
        files: dict[str, dict[str, Any]],
        symbols: list[dict[str, Any]],
        tests: list[dict[str, Any]],
        built_at: str,
    ) -> None:
        file_id = f"file:{rel}"
        docstring = ""
        try:
            tree = ast.parse(text, filename=rel)
            docstring = ast.get_docstring(tree) or ""
        except (SyntaxError, ValueError, RecursionError):
            tree = None
        nodes[file_id] = self._node(
            file_id,
            "file",
            Path(rel).name,
            rel,
            _safe_snippet(docstring) or f"Python module indexed from {rel}",
            ("python", "module"),
            {"extractor": "ast" if tree is not None else "local-file"},
            built_at,
        )
        if tree is None:
            return
        is_test = Path(rel).name.startswith("test_")
        imports: list[str] = []
        for item in ast.walk(tree):
            if isinstance(item, ast.Import):
                imports.extend(alias.name for alias in item.names)
            elif isinstance(item, ast.ImportFrom):
                module = item.module or ""
                if item.level:
                    base = Path(posixpath.dirname(rel))
                    for _ in range(max(0, item.level - 1)):
                        base = base.parent
                    module = posixpath.join(str(base).replace(os.sep, "/"), module)
                imports.append(module)
        files[rel]["imports"] = imports

        def visit(container: ast.AST, prefix: str = "") -> None:
            for item in getattr(container, "body", []):
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    qualname = f"{prefix}{item.name}"
                    is_test_symbol = is_test and (
                        item.name.startswith("test") or item.name.startswith("Test")
                    )
                    kind = "test" if is_test_symbol else "symbol"
                    node_id = f"{kind}:{rel}:{qualname}:{item.lineno}"
                    if len(symbols) + len(tests) >= MAX_SYMBOLS or node_id in nodes:
                        continue
                    doc = ast.get_docstring(item) or ""
                    summary = (
                        _safe_snippet(doc)
                        or f"{'async function' if isinstance(item, ast.AsyncFunctionDef) else 'class' if isinstance(item, ast.ClassDef) else 'function'} "
                        f"{qualname} at line {item.lineno} in {rel}"
                    )
                    tags = ("python", "test" if is_test_symbol else "symbol", qualname)
                    nodes[node_id] = self._node(
                        node_id, kind, qualname, rel, summary, tags,
                        {"extractor": "ast", "line": item.lineno}, built_at,
                    )
                    self._add_edge(edges, nodes, file_id, "defines", node_id, {"extractor": "ast"})
                    meta = {
                        "id": node_id,
                        "name": item.name,
                        "segment": (ast.get_source_segment(text, item) or "")[:4_000],
                    }
                    (tests if is_test_symbol else symbols).append(meta)
                    if isinstance(item, ast.ClassDef):
                        visit(item, f"{qualname}.")

        visit(tree)

    def _scan_typescript(
        self,
        rel: str,
        text: str,
        nodes: dict[str, dict[str, Any]],
        edges: dict[tuple[str, str, str], dict[str, Any]],
        files: dict[str, dict[str, Any]],
        symbols: list[dict[str, Any]],
        tests: list[dict[str, Any]],
        built_at: str,
    ) -> None:
        file_id = f"file:{rel}"
        nodes[file_id] = self._node(
            file_id, "file", Path(rel).name, rel,
            _safe_snippet(text) or f"TypeScript source indexed from {rel}",
            ("typescript", "tsx" if rel.endswith(".tsx") else "ts"),
            {"extractor": "local-file"},
            built_at,
        )
        imports = [match.group(1) for match in _TS_IMPORT.finditer(text)]
        files[rel]["imports"] = imports
        for match in _TS_DEF.finditer(text):
            if len(symbols) + len(tests) >= MAX_SYMBOLS:
                break
            name = match.group(1)
            line = text.count("\n", 0, match.start()) + 1
            node_id = f"symbol:{rel}:{name}:{line}"
            if node_id in nodes:
                continue
            exported = "export" in match.group(0)
            summary = f"{name} {'exported from' if exported else 'declared in'} {rel} (line {line})"
            nodes[node_id] = self._node(
                node_id, "symbol", name, rel, summary,
                ("typescript", "export" if exported else "declaration", name),
                {"extractor": "regex", "line": line}, built_at,
            )
            self._add_edge(edges, nodes, file_id, "defines", node_id, {"extractor": "regex"})
            symbols.append({"id": node_id, "name": name, "segment": ""})

    def _add_import_edges(
        self,
        nodes: dict[str, dict[str, Any]],
        edges: dict[tuple[str, str, str], dict[str, Any]],
        files: dict[str, dict[str, Any]],
    ) -> None:
        for rel, info in files.items():
            for module in info.get("imports", [])[:60]:
                module = module.strip()
                if not module:
                    continue
                if rel.endswith(".py"):
                    base = module.lstrip(".").replace(".", "/")
                    if not base or base.startswith("/"):
                        continue
                    candidates = [base, f"{base}.py"]
                    candidates += [posixpath.join(base, "__init__.py")]
                else:
                    if not module.startswith("."):
                        continue
                    target_path = posixpath.normpath(
                        posixpath.join(posixpath.dirname(rel), module)
                    )
                    if target_path.startswith(("..", "/")):
                        continue
                    candidates = [
                        target_path,
                        f"{target_path}.ts",
                        f"{target_path}.tsx",
                        posixpath.join(target_path, "index.ts"),
                        posixpath.join(target_path, "index.tsx"),
                    ]
                for candidate in candidates:
                    target = files.get(candidate)
                    if target is not None:
                        self._add_edge(
                            edges, nodes, info["id"], "imports", target["id"],
                            {
                                "extractor": info.get("extractor", "import-statement"),
                                "module": module[:120],
                            },
                        )
                        break

    def _add_test_edges(
        self,
        nodes: dict[str, dict[str, Any]],
        edges: dict[tuple[str, str, str], dict[str, Any]],
        tests: list[dict[str, Any]],
        symbols: list[dict[str, Any]],
    ) -> None:
        by_name: dict[str, list[str]] = {}
        for symbol in symbols:
            by_name.setdefault(symbol["name"], []).append(symbol["id"])
        for test in tests:
            names = dict.fromkeys(re.findall(r"[A-Za-z_]\w{3,}", test["segment"]))
            added = 0
            for name in names:
                for target in by_name.get(name, [])[:1]:
                    self._add_edge(
                        edges, nodes, test["id"], "tests", target,
                        {"extractor": "ast-reference", "symbol": name[:80]},
                    )
                    added += 1
                if added >= 8:
                    break

    # ---------------------------------------------------------------- evidence
    def _add_decisions(
        self,
        nodes: dict[str, dict[str, Any]],
        edges: dict[tuple[str, str, str], dict[str, Any]],
        built_at: str,
    ) -> None:
        count = 0
        for row in self.database.list_audit(120):
            if count >= MAX_DECISIONS:
                break
            action = str(row["action"])
            if not action.startswith(DECISION_ACTIONS):
                continue
            try:
                details = json.loads(row["details_json"])
            except (TypeError, ValueError):
                details = {}
            clean: dict[str, str] = {}
            if isinstance(details, dict):
                for field in SAFE_DECISION_FIELDS:
                    value = details.get(field)
                    if isinstance(value, (str, int, float, bool)):
                        clean[field] = _safe_snippet(value, 120)
            node_id = f"decision:audit:{row['id']}"
            summary = _safe_snippet(
                " ".join(f"{key}={value}" for key, value in clean.items())
                or f"{action} recorded decision {row['decision']}",
                MAX_SNIPPET,
            )
            nodes[node_id] = self._node(
                node_id, "decision", f"{action} · {row['decision']}", "", summary,
                ("audit", "decision", action, str(row["decision"])),
                {
                    "source": "audit_log",
                    "audit_id": int(row["id"]),
                    "fields": sorted(clean),
                    "memory_id": clean.get("memory_id", "")[:100],
                },
                built_at,
            )
            count += 1

    def _add_memories(
        self,
        nodes: dict[str, dict[str, Any]],
        edges: dict[tuple[str, str, str], dict[str, Any]],
        files: dict[str, dict[str, Any]],
        symbols: list[dict[str, Any]],
        built_at: str,
    ) -> set[str]:
        memory_ids: set[str] = set()
        for row in self.database.search_memories("", MAX_MEMORIES):
            if "state" in row.keys() and row["state"] != "active":
                continue
            memory_id = str(row["id"])
            node_id = f"memory:{memory_id}"
            memory_ids.add(memory_id)
            title = _safe_snippet(row["title"], 180)
            content = _safe_snippet(row["content"], MAX_SNIPPET)
            try:
                user_tags = json.loads(row["tags_json"])
            except (TypeError, ValueError):
                user_tags = []
            tags = ("memory", str(row["kind"]), str(row["category"]))
            tag_values = tuple(_safe_snippet(tag, 48) for tag in user_tags if isinstance(tag, str))[:6]
            nodes[node_id] = self._node(
                node_id, "memory", title, "", content, (*tags, *tag_values),
                {"source": str(row["source"])[:80], "origin": "explicit-memory-store"}, built_at,
            )
            haystack = f"{title} {content} {' '.join(tag_values)}".lower()
            candidates: list[tuple[str, dict[str, Any]]] = []
            for rel in list(files)[:MAX_FILES]:
                if Path(rel).name.lower() in haystack:
                    candidates.append((files[rel]["id"], {"term": Path(rel).name[:80]}))
            for symbol in symbols[:MAX_SYMBOLS]:
                if symbol["name"].lower() in haystack:
                    candidates.append((symbol["id"], {"term": symbol["name"][:80]}))
            for target, evidence in candidates[:8]:
                self._add_edge(edges, nodes, node_id, "mentions", target, evidence)
        return memory_ids

    @staticmethod
    def _add_decision_memory_edges(
        edges: dict[tuple[str, str, str], dict[str, Any]],
        nodes: dict[str, dict[str, Any]],
        memory_ids: set[str],
    ) -> None:
        for node_id, node in nodes.items():
            if not node_id.startswith("decision:"):
                continue
            try:
                evidence = json.loads(node["evidence_json"])
            except (TypeError, ValueError):
                continue
            memory_id = str(evidence.get("memory_id", ""))
            if memory_id in memory_ids:
                KnowledgeGraph._add_edge(
                    edges, nodes, node_id, "informs", f"memory:{memory_id}",
                    {"extractor": "audit-detail", "field": "memory_id"},
                )

    # ------------------------------------------------------------------- query
    def snapshot(self, limit: int = MAX_RESPONSE) -> dict[str, Any]:
        nodes, edges = self._rows()
        safe_limit = max(1, min(int(limit or MAX_RESPONSE), MAX_RESPONSE))
        degree: dict[str, int] = {}
        for edge in edges:
            degree[edge["source"]] = degree.get(edge["source"], 0) + 1
            degree[edge["target"]] = degree.get(edge["target"], 0) + 1
        priority = {"file": 0, "symbol": 1, "test": 2, "decision": 3, "memory": 4}
        ranked = sorted(
            nodes,
            key=lambda item: (-degree.get(item["id"], 0), priority.get(item["kind"], 9), item["id"]),
        )[:safe_limit]
        selected = {node["id"] for node in ranked}
        visible_edges = [
            edge for edge in edges if edge["source"] in selected and edge["target"] in selected
        ][:safe_limit]
        return {
            "built_at": self._built_at,
            "counts": {
                "nodes": len(nodes),
                "edges": len(edges),
                "visible_nodes": len(ranked),
                "visible_edges": len(visible_edges),
            },
            "nodes": ranked,
            "edges": visible_edges,
        }

    def search(self, query: str, limit: int = MAX_RESPONSE) -> dict[str, Any]:
        nodes, edges = self._rows()
        safe_limit = max(1, min(int(limit or MAX_RESPONSE), MAX_RESPONSE))
        query = _safe_snippet(query, 200)
        terms = _terms(query)
        if not terms:
            return {"query": "", "total": 0, "results": [], "truncated": False}

        by_id = {node["id"]: node for node in nodes}
        neighbours: dict[str, list[tuple[str, str]]] = {}
        for edge in edges:
            neighbours.setdefault(edge["source"], []).append((edge["relation"], edge["target"]))
            neighbours.setdefault(edge["target"], []).append((edge["relation"], edge["source"]))

        def lexical(node: dict[str, Any]) -> float:
            fields = {
                "title": node["title"].lower(),
                "path": node["path"].lower(),
                "summary": node["summary"].lower(),
                "tags": " ".join(str(tag) for tag in node["tags"]).lower(),
            }
            weights = {"title": 6.0, "path": 4.0, "summary": 2.0, "tags": 3.0}
            score = 0.0
            for term in terms:
                for field, weight in weights.items():
                    score += weight * _word_score(fields[field], term)
            phrase = query.lower()
            if phrase and phrase in fields["title"]:
                score += 4.0
            elif phrase and phrase in fields["summary"]:
                score += 1.0
            # Bounded neighbour signal: only real edges and real neighbour text.
            neighbour_score = 0.0
            for _, other_id in neighbours.get(node["id"], [])[:12]:
                neighbour = by_id.get(other_id)
                if neighbour is not None:
                    neighbour_score += lexical_fields(neighbour, terms)
            return score + min(1.5, neighbour_score * 0.15)

        def lexical_fields(node: dict[str, Any], words: list[str]) -> float:
            title = node["title"].lower()
            tags = " ".join(str(tag) for tag in node["tags"]).lower()
            return sum(_word_score(title, word) + 0.5 * _word_score(tags, word) for word in words)

        scored = [(lexical(node), node) for node in nodes]
        matched = [(score, node) for score, node in scored if score > 0]
        matched.sort(key=lambda item: (-item[0], item[1]["id"]))
        top = matched[:safe_limit]
        results = []
        for score, node in top:
            related: list[dict[str, str]] = []
            for relation, other_id in neighbours.get(node["id"], [])[:8]:
                if other_id in by_id:
                    related.append({"relation": relation, "id": other_id})
            results.append(
                {
                    "id": node["id"],
                    "kind": node["kind"],
                    "title": node["title"],
                    "path": node["path"],
                    "summary": node["summary"],
                    "score": round(score, 3),
                    "related": related,
                }
            )
        return {
            "query": query,
            "total": len(matched),
            "truncated": len(matched) > len(top),
            "results": results,
        }
