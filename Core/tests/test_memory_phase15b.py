"""Phase 1.5b: benchmark, secret false-positive, and KG consistency (offline)."""
from __future__ import annotations

from pathlib import Path

from xgpt_os.core.knowledge import KnowledgeGraph
from xgpt_os.core.memory import MemoryManager
from xgpt_os.database import Database
from xgpt_os.schemas import MemoryCreate


def _db(tmp_path: Path) -> Database:
    return Database(tmp_path / "state" / "xgpt.sqlite3")


SEED = [
    ("زبان", "من فارسی دوست دارم و پاسخ کوتاه میخواهم", ["زبان", "سبک"], "preference"),
    ("رنگ", "من رنگ آبی را دوست دارم", ["رنگ"], "preference"),
    ("غذا", "غذای مورد علاقه من برنج است", ["غذا"], "preference"),
    ("کار", "من در پروژه XGPT کار میکنم", ["پروژه"], "project"),
    ("ورزش", "هر صبح پیاده روی میکنم", ["عادت"], "workflow"),
    ("خطا", "اتصال Shizuku قطع شد", ["شیزوکو"], "failure"),
    ("osylik", "ترجیح من پاسخ فارسی است", ["زبان"], "preference"),
    ("یادداشت", "جلسه یادداشت شد", ["یادداشت"], "note"),
]


def test_retrieval_precision_at_4(tmp_path: Path) -> None:
    mm = MemoryManager(_db(tmp_path))
    for t, c, tags, cat in SEED:
        mm.save(MemoryCreate(title=t, content=c, tags=tags, category=cat))
    cases = [
        ("فارسی", "زبان"), ("فارسی", "osylik"), ("آبی", "رنگ"),
        ("برنج", "غذا"), ("پروژه XGPT", "کار"), ("پیاده روی", "ورزش"),
        ("شیزوکو", "خطا"), ("یادداشت", "یادداشت"), ("زبان", "زبان"),
        ("پاسخ کوتاه", "زبان"), ("رنگ آبی", "رنگ"), ("غذای مورد علاقه", "غذا"),
        ("قطع شد", "خطا"), ("جلسه", "یادداشت"), ("ترجیح", "osylik"),
        ("XGPT", "کار"), ("صبح", "ورزش"), ("فارسی دوست دارم", "زبان"),
        ("کوتاه", "زبان"), ("علاقه", "غذا"),
    ]
    hits = 0
    for query, expected_title in cases:
        top4 = mm.search(query, limit=4)
        if any(item["title"] == expected_title for item in top4):
            hits += 1
    precision = hits / len(cases)
    assert precision >= 0.85, f"precision@4={precision:.2f}"


def test_secret_classifier_false_positives(tmp_path: Path) -> None:
    mm = MemoryManager(_db(tmp_path))
    benign = [
        "من فارسی دوست دارم",
        "شماره تلفن من مهم نیست",  # sensitive marker, not secret
        "من ۱۳۴۵ متولد شدم",  # Persian date, 4 digits
        "کد پستی من ۱۲۳۴۵۶۷۸۹۰ است",  # 10 digits, not card-like
    ]
    fp = 0
    for text in benign:
        try:
            mm.save(MemoryCreate(title="benign", content=text))
        except ValueError:
            fp += 1
    # Target: zero false positives on the core benign preference; allow at most
    # one false positive from the deliberately numeric edge cases.
    assert fp <= 1, f"false positives={fp}/{len(benign)}"


def test_kg_consistency_across_lifecycle(tmp_path: Path) -> None:
    db = _db(tmp_path)
    mm = MemoryManager(db)
    kg = KnowledgeGraph(db, project_root=tmp_path)

    def memory_nodes() -> list[str]:
        kg.ensure_built()
        with db.connect() as con:
            return [r[0] for r in con.execute(
                "SELECT id FROM knowledge_nodes WHERE kind='memory'"
            )]

    item = mm.save(MemoryCreate(title="زبان", content="فارسی", tags=["زبان"]))
    assert memory_nodes().count(f"memory:{item['id']}") == 1
    mm.update(item["id"], {"content": "انگلیسی"})
    assert memory_nodes().count(f"memory:{item['id']}") == 1
    mm.soft_delete(item["id"])
    kg.ensure_built()
    with db.connect() as con:
        nodes = [r[0] for r in con.execute("SELECT id FROM knowledge_nodes WHERE kind='memory'")]
    assert f"memory:{item['id']}" not in nodes
    mm.restore(item["id"])
    assert memory_nodes().count(f"memory:{item['id']}") == 1
    mm.delete(item["id"])
    kg.ensure_built()
    with db.connect() as con:
        nodes = [r[0] for r in con.execute("SELECT id FROM knowledge_nodes WHERE kind='memory'")]
    assert f"memory:{item['id']}" not in nodes


def test_fts5_availability_probe_is_safe(tmp_path: Path) -> None:
    db = _db(tmp_path)
    assert isinstance(db.fts_available(), bool)
