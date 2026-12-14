"""本局点评：the player writes a comment on the round that just ended, and it goes into the
record file — the same "说明 / 备注" field the "保存对局" button fills in.

The file the server wrote by itself for that round is the one that gets the comment; a
table that does not record the history automatically gets the file written now, so a
comment is never lost.
"""
import pytest

from guandan.server import history
from guandan.server.room import Room


@pytest.fixture(autouse=True)
def rec_dir(tmp_path, monkeypatch):
    """The records go into a temporary folder (not the real playHistory)."""
    d = tmp_path / "playHistory"
    monkeypatch.setenv("GUANDAN_PLAY_HISTORY_DIR", str(d))
    return d


def make_room(record_history=False, human=False):
    seats = ([{"kind": "human"}] if human else []) + [{"kind": "ai"} for _ in range(4)]
    seats = seats[:4]
    return Room("real", seats, hint_model=None, length="full", seed=7,
                record_history=record_history)


def play_the_round(r, limit=500):
    """Play the round on the table until it is over (the first legal move every time).

    Goes through the room, so the automatic record is written as it would be in a game."""
    for _ in range(limit):
        if r.game.phase >= 2:
            break
        p = r.game.current
        mv = r.game.legal_moves()[0]
        r._apply(p, (mv[0], mv[1], list(mv[2])))
    return r.game.phase >= 2


def play_a_few(g, n=4):
    """The first legal move of the player to move, n times."""
    for _ in range(n):
        if g.phase >= 2:
            break
        mv = g.legal_moves()[0]
        g.apply(mv[0], mv[1], list(mv[2]))


def the_files():
    return sorted(p for p in history.list_records() for p in [p["name"]])


# ------------------------------------------------------------------ the comment lands in the file
def test_the_comment_goes_into_the_file_the_server_wrote():
    """The round was written automatically; the comment goes into that very file."""
    r = make_room(record_history=True)
    assert play_the_round(r)
    files = the_files()
    assert len(files) == 1, files
    before = history.read_record(files[0])
    assert before["note"] == history.auto_note(before)
    assert before["note"].startswith("本局打")

    name, path, updated = r.comment_round("这局接风那手打得好")
    assert updated is True
    assert name == files[0]           # the same file, not a new one
    assert len(the_files()) == 1      # and no second file was written

    after = history.read_record(files[0])
    assert after["note"].startswith("这局接风那手打得好")
    assert history.auto_note(after) in after["note"]   # the automatic note is kept
    assert after["moves"] == before["moves"]           # everything else stays as it was
    assert after["hands"] == before["hands"]


def test_a_second_comment_replaces_the_first_one():
    """Clicking 点评 twice does not pile the comments up."""
    r = make_room(record_history=True)
    assert play_the_round(r)
    r.comment_round("第一句")
    r.comment_round("第二句")
    rec = history.read_record(the_files()[0])
    assert rec["note"].startswith("第二句")
    assert "第一句" not in rec["note"]


def test_a_table_without_the_automatic_record_gets_the_file_written():
    """The comment is not lost when the table does not record the rounds by itself."""
    r = make_room(record_history=False)
    assert play_the_round(r)
    assert the_files() == []          # nothing was written automatically

    name, path, updated = r.comment_round("没有自动记录，但这句话得留下")
    assert updated is False
    assert len(the_files()) == 1
    rec = history.read_record(name)
    assert rec["note"].startswith("没有自动记录，但这句话得留下")
    assert rec["move_count"] > 0


def test_a_note_written_while_the_round_was_played_is_kept():
    """The comment goes in front of the note the file already had."""
    r = make_room(record_history=True)
    play_a_few(r.game, 4)
    r.save_round("这局我手感好")     # 保存对局 while the round is still being played
    assert play_the_round(r)

    auto = [n for n in the_files() if history.read_record(n).get("source") == "auto"]
    assert len(auto) == 1
    rec = history.read_record(auto[0])
    assert rec["note"].startswith("这局我手感好")      # the automatic file has the note

    r.comment_round("接风那手打得好")
    rec = history.read_record(auto[0])
    assert rec["note"].startswith("接风那手打得好")     # the comment comes first
    assert "这局我手感好" in rec["note"]               # the earlier note is still there
    assert history.auto_note(rec) in rec["note"]


def test_the_review_of_the_round_carries_the_comment():
    """The 复盘 button in the result dialog shows the comment as well."""
    r = make_room(record_history=True)
    assert play_the_round(r)
    r.comment_round("接风那手打得好")

    rec = r.ended_record()
    assert rec["note"].startswith("接风那手打得好")
    assert "本局打" in rec["note"]           # what the server knows about the round
    assert rec["move_count"] > 0


def test_a_comment_needs_a_round_that_ended():
    """Nothing to comment on while the round is still being played."""
    r = make_room(record_history=True)
    with pytest.raises(ValueError):
        r.comment_round("还没打完呢")


def test_the_comment_is_cut_at_2000_characters():
    """The note field is not endless."""
    r = make_room(record_history=True)
    assert play_the_round(r)
    r.comment_round("点" * 5000)
    rec = history.read_record(the_files()[0])
    auto = history.auto_note(rec)
    assert rec["note"].endswith(auto)
    assert len(rec["note"]) == 2000 + 1 + len(auto)   # the comment, then the automatic note


# ------------------------------------------------------------------ the endpoint
class FakeRequest:
    """Just enough of a request for the endpoint (who is asking)."""

    def __init__(self, host="203.0.113.7", device=""):
        self.client = type("C", (), {"host": host})()
        self.headers = {"x-guandan-device": device} if device else {}
        self.query_params = {}


def comment(room, token=None, note="测试点评", request=None):
    """Call the endpoint the way the browser does."""
    from fastapi import HTTPException

    from guandan.server import app as app_mod

    app_mod.STATE["rooms"][room.id] = room
    try:
        return app_mod.api_room_comment(
            {"room": room.id, "token": token, "note": note},
            request or FakeRequest())
    finally:
        app_mod.STATE["rooms"].pop(room.id, None)


def test_only_the_players_or_the_host_may_comment():
    """The same rule as 保存对局: a seat at the table or the host."""
    from fastapi import HTTPException

    r = make_room(record_history=True, human=True)
    assert play_the_round(r)

    # somebody from outside the table: no
    with pytest.raises(HTTPException) as e:
        comment(r)
    assert e.value.status_code == 403
    assert "点评" in e.value.detail

    # a player at the table: yes
    seat, token = r.join(0, "玩家")
    out = comment(r, token=token, note="这局我打得好")
    assert out["updated"] is True
    assert out["file"] == the_files()[0]
    rec = history.read_record(out["file"])
    assert rec["note"].startswith("这局我打得好")


def test_an_empty_comment_is_refused():
    """Nothing to save when there is nothing written."""
    from fastapi import HTTPException

    r = make_room(record_history=True, human=True)
    assert play_the_round(r)
    seat, token = r.join(0, "玩家")
    with pytest.raises(HTTPException) as e:
        comment(r, token=token, note="   ")
    assert e.value.status_code == 400
    assert len(the_files()) == 1      # the automatic file is still the only one
