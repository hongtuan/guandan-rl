"""牌局记录：保存一局牌、读回来、把它摆回牌桌。

这些用例不需要 PyTorch：直接用规则引擎。
"""
import asyncio
import os

import pytest

from guandan import _core
from guandan.server import history
from guandan.server.room import Room


@pytest.fixture(autouse=True)
def rec_dir(tmp_path, monkeypatch):
    """The records go into a temporary folder (not the real playHistory)."""
    d = tmp_path / "playHistory"
    monkeypatch.setenv("GUANDAN_PLAY_HISTORY_DIR", str(d))
    return d


def make_room(length="full"):
    seats = [{"kind": "ai"} for _ in range(4)]
    return Room("real", seats, hint_model=None, length=length, seed=7)


def play_a_few(g, n=4):
    """The first legal move of the player to move, n times."""
    for _ in range(n):
        if g.phase >= 2:
            break
        mv = g.legal_moves()[0]
        g.apply(mv[0], mv[1], list(mv[2]))


def play_the_round(r, limit=500):
    """Play the round on the table until it is over (the first legal move every time).

    Goes through the room, so the automatic record is written as it would be in a game."""
    g = r.game
    for _ in range(limit):
        if g.phase >= 2:
            break
        p = g.current
        mv = g.legal_moves()[0]
        r._apply(p, (mv[0], mv[1], list(mv[2])))
    return g.phase >= 2


# ------------------------------------------------------------------ the record itself
def test_a_fresh_round_has_four_hands_of_27_cards():
    r = make_room()
    rec = history.build_record(r, note="  这局打得不错  ")
    assert rec["format"] == history.FORMAT
    assert rec["note"] == "这局打得不错"
    assert rec["level_name"] in history.RANKS
    assert len(rec["seats"]) == 4
    for p in range(4):
        assert len(rec["hands"][str(p)]) == 27
        assert len(rec["cards_text"][str(p)]) == 27
    assert rec["result"] is None      # the round is still being played
    assert rec["move_count"] == 0


def test_the_moves_of_the_round_are_recorded():
    r = make_room()
    play_a_few(r.game, 4)
    rec = history.build_record(r, include_history=True)
    hist = r.game.history()
    assert rec["move_count"] == len(hist) > 0
    for m, (seat, kind, key, cards) in zip(rec["moves"], hist):
        assert m["seat"] == seat
        assert m["kind"] == kind
        assert m["cards"] == list(cards)
        assert m["desc"]
        assert m["trick"] >= 0
    # without the history the record is still usable
    plain = history.build_record(r, include_history=False)
    assert plain["moves"] == []
    assert plain["hands"] == rec["hands"]


def test_the_record_can_be_turned_off():
    r = make_room()
    rec = history.build_record(r, include_history=False)
    assert rec["moves"] == []


# ------------------------------------------------------------------ putting it back on the table
def test_a_recorded_round_gives_the_same_game_back():
    r = make_room()
    play_a_few(r.game, 5)
    rec = history.build_record(r)
    g2 = history.rebuild_game(rec)
    for p in range(4):
        assert list(g2.hand(p)) == list(r.game.hand(p))
        assert list(g2.played(p)) == list(r.game.played(p))
    assert list(g2.history()) == list(r.game.history())
    assert g2.level == r.game.level
    assert list(g2.team_level) == list(r.game.team_level)


def test_a_record_that_does_not_fit_the_table_is_refused():
    r = make_room()
    rec = history.build_record(r)
    bad = dict(rec)
    bad["hands"] = {"0": [0], "1": [], "2": [], "3": []}
    with pytest.raises(ValueError):
        history.rebuild_game(bad)


def test_a_move_that_cannot_be_played_is_refused():
    r = make_room()
    rec = history.build_record(r)
    bad = dict(rec)
    bad["moves"] = [{"i": 0, "seat": 0, "kind": 1, "key": 0, "cards": [0], "desc": "单张"}]
    with pytest.raises(ValueError):
        history.rebuild_game(bad)


# ------------------------------------------------------------------ the files
def test_a_record_is_written_and_read_back():
    r = make_room()
    rec = history.build_record(r, note="备注")
    name, path = history.write_record(rec)
    assert name.startswith("gdh_") and name.endswith(".json")
    assert len(name) == len("gdh_2026_01_02_03_04_05.json")
    assert os.path.isfile(path)
    back = history.read_record(name)
    assert back["note"] == "备注"
    assert back["hands"] == rec["hands"]
    assert back["file"] == name


def test_two_records_in_the_same_second_do_not_overwrite_each_other():
    r = make_room()
    rec = history.build_record(r)
    n1, _ = history.write_record(rec)
    n2, _ = history.write_record(rec)
    assert n1 != n2
    assert n2.startswith(n1[:-5]) and n2.endswith(".json")
    assert len(history.list_records()) == 2


def test_a_file_name_that_is_not_a_record_is_refused():
    for bad in ["../settings.json", "x.json", "gdh_x.json", "", "gdh_2026_01_02_03_04_05.json/../x"]:
        with pytest.raises(ValueError):
            history.read_record(bad)


def test_the_list_of_records_is_newest_first():
    r = make_room()
    rec = history.build_record(r, note="一局")
    name, _ = history.write_record(rec)
    files = history.list_records()
    assert len(files) == 1
    assert files[0]["name"] == name
    assert files[0]["note"] == "一局"
    assert files[0]["level_name"] == rec["level_name"]


# ------------------------------------------------------------------ the automatic record
def test_the_round_is_written_when_it_ends():
    r = make_room()
    r.record_history = True
    assert play_the_round(r), "the round did not end"
    files = history.list_records()
    assert len(files) == 1
    rec = history.read_record(files[0]["name"])
    assert rec["source"] == "auto"
    assert f"本局打 {rec['level_name']}" in rec["note"]
    assert "最终排名" in rec["note"]
    assert rec["result"] is not None
    assert len(rec["result"]["order"]) == 4
    assert rec["move_count"] > 0
    for p in range(4):
        assert len(rec["hands"][str(p)]) == 27


def test_nothing_is_written_when_the_recording_is_off():
    r = make_room()
    r.record_history = False
    assert play_the_round(r)
    assert history.list_records() == []


def test_the_note_of_an_automatic_record_says_the_level_and_the_ranking():
    rec = history.build_record(make_room())
    rec["seats"] = [{"seat": i, "name": n} for i, n in enumerate(["甲", "乙", "丙", "丁"])]
    rec["result"] = {"order": [0, 2, 1, 3], "win_team": 0, "gain": 3, "match_over": False,
                     "before": [0, 0], "after": [3, 0], "a_reset": False}
    note = history.auto_note(rec)
    assert f"本局打 {rec['level_name']}" in note
    assert "最终排名" in note
    assert "头游 甲" in note
    assert "末游 丁" in note


def test_a_note_of_a_player_is_kept_in_the_automatic_record():
    r = make_room()
    r.record_history = True
    r.manual_note = "我这局留了一手好牌"
    assert play_the_round(r)
    rec = history.read_record(history.list_records()[0]["name"])
    assert rec["note"].startswith("我这局留了一手好牌")
    assert "最终排名" in rec["note"]


# ------------------------------------------------------------------ playing a recording back
def test_a_recording_is_put_back_on_the_table():
    r = make_room()
    assert play_the_round(r)
    g = r.game
    rec = history.build_record(r)
    assert rec["move_count"] > 0

    table = make_room()
    table.load_record(rec)
    assert table.tape is not None
    assert len(table.tape) == rec["move_count"]
    assert table.round_no == rec["round_no"]
    # the table starts with the recorded hands, the moves come from the recording
    for p in range(4):
        assert list(table.game.hand(p)) == list(g.dealt(p))
    played = 0
    while table.tape is not None:
        seat = table.game.current
        mv = table.next_tape_move(seat)
        if mv is None:
            break
        table._apply(seat, mv, "tape")
        played += 1
    assert played == rec["move_count"]
    # the round ends on its own
    assert table.game.phase >= 2
    assert list(table.game.finished) == list(g.finished)


def test_a_redeal_stops_the_playback():
    """The cards are dealt again: a recording does not fit them any more."""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room()
    table.load_record(rec)
    assert table.tape is not None
    asyncio.run(table.do_redeal())
    assert table.tape is None


def test_a_recording_that_does_not_fit_the_table_stops_the_playback():
    """A move of a player who is not the one to move ends the playback (no wrong cards)."""
    table = make_room()
    table.tape = [{"i": 0, "seat": 2, "kind": 1, "key": 0, "cards": [0]}]
    table.tape_i = 0
    assert table.next_tape_move(0) is None
    assert table.tape is None


# ------------------------------------------------------------------ saving the round that just ended
def test_the_round_that_just_ended_can_be_saved():
    """The button in the result dialog saves the round that just ended."""
    r = make_room()
    assert play_the_round(r)
    name, path = r.save_round("刚打完的这一局", True, ended=True)
    rec = history.read_record(name)
    assert rec["note"] == "刚打完的这一局"
    assert rec["result"] is not None          # the round is over, the result is known
    assert len(rec["result"]["order"]) == 4
    assert rec["move_count"] > 0
    assert rec["level_name"]


def test_the_ended_round_is_saved_even_when_the_next_one_has_started():
    """The table moves on to the next round, the result dialog is still open."""
    r = make_room()
    assert play_the_round(r)
    ended_level = r.game.level
    ended_order = list(r.game.last_result()[0])
    # the table deals the next round, like the game loop does
    r.game = r.new_game()
    r.base_totals = list(r.totals)
    r.base_points = list(r.points)
    r.base_score = list(r.score)
    name, _ = r.save_round("刚打完的这一局", True, ended=True)
    rec = history.read_record(name)
    assert rec["result"] is not None
    assert list(rec["result"]["order"]) == ended_order
    assert rec["level"] == ended_level


def test_saving_the_running_round_saves_the_running_round():
    """The button in the top bar saves the round that is being played."""
    r = make_room()
    play_a_few(r.game, 3)
    name, _ = r.save_round("打到一半", True)
    rec = history.read_record(name)
    assert rec["result"] is None       # the round is not over yet
    assert rec["move_count"] == len(r.game.history())


# ------------------------------------------------------------------ 复盘: looking at the round that just ended
def test_the_round_that_just_ended_can_be_reviewed():
    """The 复盘 button in the result dialog shows the round that just ended."""
    r = make_room()
    assert play_the_round(r)
    rec = r.ended_record()
    assert rec["format"] == history.FORMAT
    assert rec["source"] == "review"
    assert rec["result"] is not None          # the round is over, the result is known
    assert len(rec["result"]["order"]) == 4
    assert rec["move_count"] > 0               # every move of the round is in there
    assert len(rec["moves"]) == rec["move_count"]
    for p in range(4):
        assert len(rec["hands"][str(p)]) == 27
    # the record can be looked at like any other one (the review window replays it)
    g2 = history.rebuild_game(rec)
    assert list(g2.history()) == list(r.ended_game.history())
    # ... and looking at it does not write a file
    assert history.list_records() == []


def test_there_is_nothing_to_review_before_a_round_has_ended():
    r = make_room()
    play_a_few(r.game, 3)
    with pytest.raises(ValueError):
        r.ended_record()


def test_the_round_that_is_reviewed_is_the_one_that_just_ended():
    """The table moves on to the next round: the review still shows the round that ended."""
    r = make_room()
    assert play_the_round(r)
    ended_level = r.game.level
    ended_order = list(r.game.last_result()[0])
    r.game = r.new_game()          # the table deals the next round
    rec = r.ended_record()
    assert rec["level"] == ended_level
    assert list(rec["result"]["order"]) == ended_order
    assert rec["move_count"] > 0


def test_the_note_of_a_player_does_not_leak_into_the_next_round():
    """A note belongs to one round only."""
    r = make_room()
    play_a_few(r.game, 2)
    r.save_round("这一局的备注", True)
    assert r.manual_note == "这一局的备注"
    r.snapshot_round()                  # the next round starts
    assert r.manual_note == ""


def test_a_recording_can_be_played_again_instead_of_played_back():
    """重玩：这一局摆回牌桌，重新打一遍 —— 手牌、级牌都来自记录，AI 重新想。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)

    table = make_room()
    table.load_record(rec, replay=True)
    # no tape: the table plays the round itself, the AI thinks again
    assert table.tape is None, "the round should be played again, not played back"
    assert table.pending_replay
    # the hands and the level come from the record (the round that will be played)
    for p in range(4):
        assert list(table.round_start.hand(p)) == list(r.game.dealt(p))
    assert table.round_start.level == rec["level"]
    assert list(table.round_start.team_level) == list(rec["team_level"])
    assert table.round_no == rec["round_no"]
    # the round is ready to be played again: the same hands, the first player to move
    assert table.round_leader == rec["leader"]


# ------------------------------------------------------------------ the AI's decisions in the record
def a_decision(r, seat, mv):
    """Record a decision the way the room does when the AI plays."""
    r.record_decision(seat, mv, {"source": "net", "reason": {"code": "net"}, "alts": []})


def test_the_decisions_of_the_ai_go_into_the_record():
    r = make_room()
    p = r.game.current
    mv = r.game.legal_moves()[0]
    a_decision(r, p, mv)
    rec = history.build_record(r)
    assert rec["ai_log"], "the decision is not in the record"
    e = rec["ai_log"][0]
    assert e["move"]["kind"] == mv[0]
    assert e["reason"].get("code")
    assert e["text"], "the decision has no word about it"


def test_the_decision_lands_on_the_move_it_was_played_on():
    """The decision is recorded before the move is played, so the number of moves so far
    is exactly the index the move gets in the record."""
    r = make_room()
    g = r.game
    p = g.current
    mv = g.legal_moves()[0]
    a_decision(r, p, mv)
    r._apply(p, (mv[0], mv[1], list(mv[2])))
    rec = history.build_record(r)
    e = rec["ai_log"][0]
    assert e["i"] == 0
    assert rec["moves"][e["i"]]["i"] == e["i"]
    assert rec["moves"][e["i"]]["seat"] == p


def test_the_review_of_the_round_carries_the_decisions():
    r = make_room()
    p = r.game.current
    mv = r.game.legal_moves()[0]
    a_decision(r, p, mv)
    assert play_the_round(r)
    rec = r.ended_record()
    assert rec["ai_log"], "the review does not carry the decisions"
    assert rec["ai_log"][0]["i"] == 0
    assert rec["ai_log"][0]["move"]["kind"] == mv[0]


def test_the_decisions_of_a_round_do_not_leak_into_the_next_one():
    r = make_room()
    p = r.game.current
    mv = r.game.legal_moves()[0]
    a_decision(r, p, mv)
    assert r.ai_log
    r.snapshot_round()      # a new round begins
    assert r.ai_log == {}, "the decisions of the round before are still there"


def test_an_old_record_without_the_decisions_still_reads():
    """The records written before this feature have no ai_log: they must still read."""
    import json

    r = make_room()
    rec = history.build_record(r)
    rec.pop("ai_log", None)
    name = "gdh_2020_01_01_00_00_00.json"
    with open(os.path.join(history.history_dir(), name), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
    back = history.read_record(name)
    assert back["move_count"] >= 0
    assert "ai_log" not in back


def test_the_decision_says_which_trick_it_was():
    """The decisions say which trick (轮) the play belongs to."""
    r = make_room()
    g = r.game
    p = g.current
    mv = g.legal_moves()[0]
    a_decision(r, p, mv)
    assert r.ai_log[p][-1]["trick"] == 1, "the first play is in the first trick"
    # play the round: the trick number grows (a trick ends when everybody else passed)
    for _ in range(40):
        if g.phase >= 2:
            break
        p = g.current
        mv = g.legal_moves()[0]
        a_decision(r, p, mv)
        r._apply(p, (mv[0], mv[1], list(mv[2])))
    tricks = [e["trick"] for e in r.ai_log_entries()]
    assert tricks == sorted(tricks), tricks
    assert tricks[-1] > 1, "the trick number did not grow"
    assert max(tricks) <= len(tricks), "more tricks than plays"
