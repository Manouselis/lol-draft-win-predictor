import copy
import json
import sqlite3
from contextlib import closing

import pytest

from loldraft.champions import parse_catalog
from loldraft.ingestion import InvalidMatch, import_file, normalize
from loldraft.schemas import Settings
from loldraft.storage import Store


def test_normalization_discards_all_player_identifiers(raw):
    match = normalize(raw)
    assert match["region"] == "EUW1"
    assert match["patch"] == "16.20"
    assert len(match["blue"]) == len(match["red"]) == 5
    assert match["blue_win"] is True
    assert "SYNTHETIC_PRIVATE_FIELD" not in json.dumps(match)
    assert "puuid" not in json.dumps(match)


@pytest.mark.parametrize("change", [
    {"gameDuration": 300}, {"queueId": 450}, {"mapId": 12}, {"gameMode": "ARAM"},
    {"gameStartTimestamp": 1, "gameCreation": 1}, {"gameVersion": "unknown"},
])
def test_invalid_and_older_than_month_rejected(raw, change):
    raw["info"].update(change)
    with pytest.raises(InvalidMatch):
        normalize(raw)


def test_remakes_duplicate_champions_and_bad_outcomes_rejected(raw):
    for field, value in (("gameEndedInEarlySurrender", True), ("championId", 2), ("win", False)):
        broken = copy.deepcopy(raw)
        broken["info"]["participants"][0][field] = value
        with pytest.raises(InvalidMatch):
            normalize(broken)


def test_region_queue_patch_filter(raw):
    for scope in ({"region": "NA1"}, {"queue": 440}, {"patches": ["16.19"]}):
        with pytest.raises(InvalidMatch):
            normalize(raw, **scope)


def test_match_id_deduplication_and_resumable_jsonl(tmp_path, raw):
    store = Store(tmp_path / "db")
    path = tmp_path / "SYNTHETIC.jsonl"
    path.write_text(json.dumps(raw) + "\n" + json.dumps(raw) + "\n{broken}\n")
    assert import_file(path, store)["imported"] == 1
    assert store.stats()["matches"] == 1
    second = import_file(path, store)
    assert second["imported"] == 0
    assert second["duplicate"] == 2
    assert second["rejected"] == 1


def test_retention_keeps_newest_matches_when_opening_and_writing_an_existing_database(tmp_path, raw, monkeypatch):
    monkeypatch.setattr("loldraft.storage.MAX_STORED_MATCHES", 3)
    match = normalize(raw)
    start = match["started_at"]

    def at(index, offset):
        return {**match, "match_id": f"EUW1_{index}", "started_at": start + offset}

    # Build a database with the match schema used before retention was added.
    with closing(sqlite3.connect(tmp_path / "matches.sqlite3")) as db, db:
        db.execute("""CREATE TABLE matches (match_id TEXT PRIMARY KEY, started_at INTEGER NOT NULL,
                    patch TEXT NOT NULL, region TEXT NOT NULL, queue INTEGER NOT NULL,
                    blue_win INTEGER NOT NULL, payload TEXT NOT NULL, inserted_at INTEGER NOT NULL)""")
        for row in (at(1, -5), at(2, -3), at(3, -3), at(4, -1)):
            db.execute("INSERT INTO matches VALUES (?,?,?,?,?,?,?,?)", (
                row["match_id"], row["started_at"], row["patch"], row["region"], row["queue"],
                row["blue_win"], json.dumps(row), start,
            ))
    store = Store(tmp_path)
    assert [row["match_id"] for row in store.recent()] == ["EUW1_2", "EUW1_3", "EUW1_4"]
    store.enqueue(["EUW1_6"])
    assert not store.insert(at(4, 0))
    store.insert(at(5, -10))
    store.insert(at(6, 0))
    store = Store(tmp_path)
    assert [row["match_id"] for row in store.recent()] == ["EUW1_3", "EUW1_4", "EUW1_6"]
    assert store.stats()["stored_total"] == 3
    assert store.pending("EUW1") == ["EUW1_6"]


def test_legacy_collection_target_is_capped():
    assert Settings(target_matches=1_000_000).target_matches == 250_000


def test_single_json_and_array_import(tmp_path, raw):
    store = Store(tmp_path / "db")
    for name, value in (("single.json", raw), ("array.json", [raw, raw])):
        path = tmp_path / name
        path.write_text(json.dumps(value))
        import_file(path, store)
    assert store.stats()["matches"] == 1


def test_match_queue_survives_reopening(tmp_path):
    store = Store(tmp_path)
    store.enqueue(["EUW1_1", "EUW1_1", "NA1_2"])
    assert store.pending("EUW1") == ["EUW1_1"]
    store.downloaded("EUW1_1")
    assert not Store(tmp_path).pending("EUW1")


def test_training_readiness_excludes_the_oldest_day(tmp_path, raw):
    from loldraft.config import now_ts
    store = Store(tmp_path)
    current = copy.deepcopy(raw)
    aging = copy.deepcopy(raw)
    aging["metadata"]["matchId"] = "EUW1_123"
    aging["info"]["gameStartTimestamp"] = (now_ts() - int(29.5 * 86400)) * 1000
    store.insert(normalize(current))
    store.insert(normalize(aging))
    stats = store.stats()
    assert stats["matches"] == 2
    assert stats["training_matches"] == stats["aging_matches"] == 1
    assert stats["training_window_days"] == 29


def test_database_connections_close_and_failed_transactions_roll_back(tmp_path):
    store = Store(tmp_path)
    with pytest.raises(RuntimeError):
        with store.connect() as database:
            database.execute("INSERT INTO meta VALUES ('rollback-test','true')")
            raise RuntimeError("SYNTHETIC interrupted write")
    assert store.get_meta("rollback-test") is None
    with pytest.raises(sqlite3.ProgrammingError):
        database.execute("SELECT 1")


def test_champion_numeric_key_is_not_display_name():
    data = parse_catalog({"data": {"Jinx": {"key": "222", "id": "Jinx", "name": "Jinx"},
                                     "MonkeyKing": {"key": "62", "id": "MonkeyKing", "name": "Wukong"}}}, "16.20.1")
    assert next(c for c in data["champions"] if c["name"] == "Wukong")["id"] == 62
    assert data["champions"][0]["id"] == 222
    assert "/16.20.1/" in data["champions"][0]["portrait"]
