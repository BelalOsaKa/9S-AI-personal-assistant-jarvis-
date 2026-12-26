"""The daily backup, and putting one back."""

import sqlite3
import zipfile
from datetime import date, timedelta

import pytest
from test_core import completion, make_agent, make_settings, run

from nines import backup
from nines.memory import Memory


@pytest.fixture
def place(tmp_path, monkeypatch):
    root, data = tmp_path / "project", tmp_path / "data"
    root.mkdir()
    data.mkdir()
    (root / ".env").write_text("KEY=old", encoding="utf-8")
    (data / "avatar").mkdir()
    (data / "avatar" / "idle_1.png").write_bytes(b"png")
    (data / "9s.log").write_text("not this", encoding="utf-8")
    monkeypatch.setattr(backup, "ROOT", root)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    settings = make_settings(data)
    settings.backup_folder = tmp_path / "backup"
    return settings, root, data


def test_a_backup_brings_everything_back(place):
    settings, root, data = place
    memory = Memory(data / "9s.db")
    memory.add_fact("Likes tea")  # still only in the second file, 9s.db-wal
    file = backup.make(settings)[0]
    assert backup.make(settings) == []  # once a day
    assert sorted(zipfile.ZipFile(file).namelist()) == [".env", "9s.db", "avatar/idle_1.png"]
    memory.add_fact("Something wrong")
    memory.close()
    (root / ".env").write_text("KEY=new", encoding="utf-8")
    (data / "avatar" / "idle_1.png").unlink()
    said = backup.restore(settings, file)
    memory = Memory(data / "9s.db")
    assert [f["text"] for f in memory.facts()] == ["Likes tea"] and "1 pictures" in said
    memory.close()
    assert (root / ".env").read_text(encoding="utf-8") == "KEY=new"  # newer keys stay
    aside = next(data.glob("before-restore*"))
    with sqlite3.connect(aside / "9s.db") as db:  # nothing is lost
        assert db.execute("SELECT count(*) FROM facts").fetchone()[0] == 2
    db.close()


def test_a_new_laptop_gets_the_keys_too(place):
    settings, root, data = place
    Memory(data / "9s.db").close()
    file = backup.make(settings)[0]
    (root / ".env").unlink()
    (data / "9s.db").unlink()
    backup.restore(settings, file)
    assert (root / ".env").read_text(encoding="utf-8") == "KEY=old" and (data / "9s.db").exists()


def test_old_backups_go_but_not_all(place):
    settings, _, data = place
    Memory(data / "9s.db").close()
    (settings.backup_folder).mkdir()
    (settings.backup_folder / "mine.zip").write_bytes(b"x")
    for days in range(100, -1, -1):
        (settings.backup_folder / f"9S {date(2030, 6, 15) - timedelta(days=days)}.zip").write_bytes(b"x")
    backup.make(settings, today=date(2030, 6, 16))
    names = [f.name for f in backup.backups(settings.backup_folder)]
    assert names == [f"9S 2030-06-{d}.zip" for d in range(16, 9, -1)] + [
        "9S 2030-05-31.zip", "9S 2030-04-30.zip", "9S 2030-03-31.zip"]
    assert (settings.backup_folder / "mine.zip").exists()


def test_a_damaged_memory_does_not_replace_good_backups(place):
    settings, _, data = place
    (data / "9s.db").write_bytes(b"this is not a database at all" * 500)
    with pytest.raises((backup.BackupError, sqlite3.DatabaseError)):
        backup.make(settings)
    assert backup.backups(settings.backup_folder) == []


@pytest.mark.parametrize("content", [None, {"../evil.txt": b"x"}, {"9s.db": b"broken" * 900}])
def test_a_bad_file_changes_nothing(place, tmp_path, content):
    settings, root, data = place
    memory = Memory(data / "9s.db")
    memory.add_fact("Likes tea")
    memory.close()
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"no zip")
    if content:
        with zipfile.ZipFile(bad, "w") as z:
            for name, raw in content.items():
                z.writestr(name, raw)
    with pytest.raises(backup.BackupError):
        backup.restore(settings, bad)
    memory = Memory(data / "9s.db")
    assert len(memory.facts()) == 1 and not list(data.glob("before-restore*")) and not (tmp_path / "evil.txt").exists()
    memory.close()


def test_the_second_place_may_be_missing(place, tmp_path):
    settings, _, data = place
    Memory(data / "9s.db").close()
    settings.backup_second = tmp_path / "usb"
    assert len(backup.make(settings)) == 2
    settings.backup_second = type(tmp_path)("Q:/not plugged in")
    assert len(backup.make(settings, today=date(2040, 1, 1))) == 1


def test_9s_says_once_that_it_failed(tmp_path, monkeypatch):
    agent = make_agent(tmp_path, lambda r: completion("x"))
    told = []
    agent.on_reminder = told.append

    def full(settings):
        raise OSError("disk full")
    monkeypatch.setattr(backup, "make", full)
    run(agent._tidy())
    run(agent._tidy())
    assert len(told) == 1 and "backup" in told[0]


def test_no_restore_while_9s_runs(place, monkeypatch, capsys):
    settings, *_ = place
    monkeypatch.setattr("nines.config.load_settings", lambda: settings)
    monkeypatch.setattr(backup, "_running", lambda port: True)
    assert backup.main(["--restore"]) == 1 and "Quit it" in capsys.readouterr().out
