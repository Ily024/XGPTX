from __future__ import annotations

from pathlib import Path

from xgpt_os.database import Database


def test_database_directory_and_file_are_private_and_secure_delete_is_enabled(
    tmp_path: Path,
) -> None:
    path = tmp_path / "private" / "xgpt.sqlite3"
    database = Database(path)
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
    with database.connect() as connection:
        assert connection.execute("PRAGMA secure_delete").fetchone()[0] == 1
