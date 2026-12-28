import json
import sqlite3
import zipfile

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db as dbmod
from app.db import Base
from app.migrations import migrate
from app.models import Task
from app.services import backup


def test_backup_restore_and_export(tmp_path, monkeypatch):
    path = tmp_path / "life.db"
    migrate(path)
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(backup, "database_path", lambda: path)
    monkeypatch.setattr(backup, "engine", engine)
    S = sessionmaker(bind=engine)
    with S() as s:
        s.add(Task(title="original")); s.commit()
    made = backup.create()
    with S() as s:
        s.query(Task).delete(); s.add(Task(title="later")); s.commit()
        z = backup.export_zip(s, tmp_path / "out" / "x.zip")
    assert json.loads(zipfile.ZipFile(z).read("tasks.json"))[0]["title"] == "later"
    r = backup.restore(made.name)
    with S() as s:
        assert [t.title for t in s.query(Task)] == ["original"]
    saved = sqlite3.connect(tmp_path / "backups" / r["previous_state_saved_as"])
    assert saved.execute("SELECT title FROM tasks").fetchone()[0] == "later"
    assert backup.daily() and backup.daily() is None
    assert dbmod.Base is Base


def test_setup_keeps_unrelated_settings(tmp_path):
    from app.cli.setup import write_env
    env = tmp_path / ".env"
    env.write_text("# mine\nLIFE_OS_TIMEZONE=Europe/London\nLIFE_OS_AI_MODEL=old\n")
    write_env({"LIFE_OS_AI_MODEL": "new", "LIFE_OS_EMBED_MODEL": "e"}, env)
    assert env.read_text() == "# mine\nLIFE_OS_TIMEZONE=Europe/London\nLIFE_OS_AI_MODEL=new\nLIFE_OS_EMBED_MODEL=e\n"
