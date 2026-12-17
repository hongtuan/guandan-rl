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


# ------------------------------------------------------------------ the note on one move
def test_a_note_on_one_move_goes_into_the_file():
    """The note on a step of the replay goes into the record file of that round."""
    r = make_room(record_history=True)
    assert play_the_round(r)
    name = the_files()[0]
    before = history.read_record(name)
    assert before["move_count"] > 0

    file_name, path = r.note_round(0, "这手接早了", by="小明")
    assert file_name == name, "the note went into another file"
    after = history.read_record(name)
    assert after["notes"]["0"]["text"] == "这手接早了"
    assert after["notes"]["0"]["by"] == "小明"
    assert after["notes"]["0"]["at"], "the note has no time on it"
    assert after["moves"] == before["moves"], "the moves must not change"


def test_a_note_on_a_move_that_is_not_there_is_refused():
    r = make_room(record_history=True)
    assert play_the_round(r)
    with pytest.raises(ValueError):
        r.note_round(9999, "这一步不存在")
    with pytest.raises(ValueError):
        r.note_round(-1, "这一步不存在")


def test_an_empty_note_takes_the_old_one_away():
    r = make_room(record_history=True)
    assert play_the_round(r)
    name = the_files()[0]
    r.note_round(1, "先写一句")
    r.note_round(1, "")
    rec = history.read_record(name)
    assert not (rec.get("notes") or {}).get("1")


def test_a_note_needs_a_round_that_ended():
    r = make_room(record_history=True)
    with pytest.raises(ValueError):
        r.note_round(0, "还没打完")


def test_the_note_of_a_move_survives_a_comment_on_the_round():
    r = make_room(record_history=True)
    assert play_the_round(r)
    name = the_files()[0]
    r.note_round(2, "这一步的点评")
    r.comment_round("整局的一句话")
    rec = history.read_record(name)
    assert rec["notes"]["2"]["text"] == "这一步的点评"
    assert rec["note"].startswith("整局的一句话")


def test_a_table_without_the_automatic_record_gets_the_file_written_for_a_note():
    r = make_room(record_history=False)
    assert play_the_round(r)
    assert the_files() == []
    name, path = r.note_round(0, "没有自动记录，但这句话也得留下")
    assert len(the_files()) == 1
    rec = history.read_record(name)
    assert rec["notes"]["0"]["text"] == "没有自动记录，但这句话也得留下"


# ------------------------------------------------------------------ the endpoints
def note_on_a_move(room, token=None, i=0, text="这一步的点评", request=None):
    from guandan.server import app as app_mod

    app_mod.STATE["rooms"][room.id] = room
    try:
        return app_mod.api_room_note(
            {"room": room.id, "token": token, "i": i, "text": text},
            request or FakeRequest())
    finally:
        app_mod.STATE["rooms"].pop(room.id, None)


def test_the_endpoint_puts_the_note_into_the_file():
    r = make_room(record_history=True, human=True)
    assert play_the_round(r)
    seat, token = r.join(0, "玩家")
    out = note_on_a_move(r, token=token, i=0, text="这手该过")
    assert out["file"] == the_files()[0]
    rec = history.read_record(out["file"])
    assert rec["notes"]["0"]["text"] == "这手该过"


def test_only_the_players_or_the_host_may_write_a_note():
    from fastapi import HTTPException

    r = make_room(record_history=True, human=True)
    assert play_the_round(r)
    with pytest.raises(HTTPException) as e:
        note_on_a_move(r)
    assert e.value.status_code == 403


def test_a_note_on_a_step_that_is_not_there_is_refused():
    from fastapi import HTTPException

    r = make_room(record_history=True, human=True)
    assert play_the_round(r)
    seat, token = r.join(0, "玩家")
    with pytest.raises(HTTPException) as e:
        note_on_a_move(r, token=token, i=9999, text="不存在的一步")
    assert e.value.status_code == 400


def test_the_history_endpoint_puts_the_note_into_the_file():
    from guandan.server import app as app_mod

    r = make_room(record_history=True)
    assert play_the_round(r)
    name = the_files()[0]
    rec = app_mod.api_history_note({"name": name, "i": 0, "text": "从记录里写"},
                                   FakeRequest())
    assert rec["notes"]["0"]["text"] == "从记录里写"
    assert history.read_record(name)["notes"]["0"]["text"] == "从记录里写"


def test_the_history_endpoint_refuses_a_file_that_is_not_a_record():
    from fastapi import HTTPException

    from guandan.server import app as app_mod

    with pytest.raises(HTTPException) as e:
        app_mod.api_history_note({"name": "../../etc/passwd", "i": 0, "text": "x"},
                                 FakeRequest())
    assert e.value.status_code == 404


def test_who_may_write_a_note(monkeypatch, tmp_path):
    """The host and the players logged in with WeChat may write; a guest coming in through
    the public site may not (unless the host has turned the guest restrictions off); on the
    local network everybody may, because WeChat login does not work there."""
    from guandan.server import app as app_mod
    from guandan.server import perm

    monkeypatch.setenv("GUANDAN_HOME", str(tmp_path))

    def as_user(user=None, admin=False, public=True):
        monkeypatch.setattr(app_mod, "ident", lambda request: {
            "user": user, "admin": admin, "device": "", "public": public,
            "host": "1.2.3.4", "token": None, "local": False})

    perm.update(guest_restrict=True)
    as_user()
    assert app_mod.can_write_note(FakeRequest()) is False, "a guest may not write"
    as_user(admin=True)
    assert app_mod.can_write_note(FakeRequest()) is True, "the host may write"
    as_user(user={"uid": "u"})
    assert app_mod.can_write_note(FakeRequest()) is True, "a logged-in player may write"
    as_user(public=False)
    assert app_mod.can_write_note(FakeRequest()) is True, "the local network may write"

    # the host can turn the guest restrictions off
    perm.update(guest_restrict=False)
    as_user()
    assert app_mod.can_write_note(FakeRequest()) is True
