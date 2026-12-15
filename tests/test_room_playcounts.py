"""What the card counter shows besides the cards that are left: how many times each player
led this round, and how many combinations of each kind they played.

The lead is the first play of a trick — that is how a player comes by the lead: the random
one at the start of a round, the one the tribute gives, the one won in a trick and the one
after a 接风.
"""
import pytest

from guandan import _core
from guandan.paths import default_model
from guandan.server.room import Room

pytest.importorskip("numpy")

LEVEL = 7  # the level card is 9, so the wild card (heart 9) is out of the way

# the kinds the engine knows (src/moves.rs)
KIND_PASS = 0
KIND_SINGLE, KIND_PAIR, KIND_TRIPLE = 1, 2, 3
KIND_FULL_HOUSE, KIND_STRAIGHT = 4, 5
KIND_TUBE, KIND_PLATE = 6, 7
KIND_BOMB, KIND_FLUSH, KIND_JOKER_BOMB = 8, 9, 10


@pytest.fixture(scope="module")
def model():
    m = default_model()
    if not m:
        pytest.skip("no model available")
    return m


def make_room(model, seed=4242):
    seats = [{"kind": "ai", "model": model} for _ in range(4)]
    return Room("real", seats, hint_model=model, timeout=0, seed=seed)


def game_with(hands, current=0, level=LEVEL):
    g = _core.Game(1)
    g.set_view([0, 0], 0, level, hands, current)
    return g


def play(room, kind):
    """The player to move plays the first legal combination of that kind."""
    moves = [tuple(m) for m in room.game.legal_moves()]
    mv = next((m for m in moves if m[0] == kind), None)
    if mv is None:
        return None
    room._apply(room.game.current, mv)
    return mv


def test_the_lead_is_the_first_play_of_a_trick(model):
    """The player who opens a trick has led it; the others have not."""
    room = make_room(model)
    # seat 0 holds the level card (♠9, the strongest there is), so nobody can beat it
    room.game = game_with([[28], [0], [4], [8]], current=0)
    play(room, KIND_SINGLE)
    assert room.leads == [1, 0, 0, 0], "the opener led once"
    # the others have to pass: passing is not a lead
    for _ in range(3):
        play(room, KIND_PASS)
    assert room.leads == [1, 0, 0, 0], "passing is not a lead"
    assert room.trick == {}, "the trick should have ended"


def test_the_lead_follows_the_trick_winner(model):
    """Whoever leads the next trick has led once more."""
    room = make_room(model)
    room.game = game_with([[28], [0], [4], [8]], current=0)
    play(room, KIND_SINGLE)      # seat 0 leads
    for _ in range(3):
        play(room, KIND_PASS)   # the others cannot beat it: the trick is over
    assert room.leads == [1, 0, 0, 0]
    # the engine hands the lead to the next player to act: the winner of the trick, or
    # their partner when the winner went out (接风)
    leader = room.game.current
    play(room, KIND_SINGLE)
    assert room.leads[leader] == 1, "the new leader led once"
    assert sum(room.leads) == 2, "two leads so far"


def test_a_partner_takes_the_lead_after_a_jiefeng(model):
    """接风: a player who goes out with an unbeatable card hands the lead to their partner."""
    room = make_room(model)
    # seat 0 has only the level card: it goes out with it and nobody can beat it
    room.game = game_with([[28], [0], [4], [8]], current=0)
    play(room, KIND_SINGLE)      # seat 0 leads and goes out
    for _ in range(3):
        play(room, KIND_PASS)
    # seats 0 and 2 are partners, so seat 2 takes the lead
    assert room.game.current == 2, "the partner of the player who went out leads"
    play(room, KIND_SINGLE)
    assert room.leads == [1, 0, 1, 0], "the partner took the lead after the 接风"


def test_the_kind_of_every_combination_is_counted(model):
    """Each combination is counted under its own kind."""
    room = make_room(model)
    room.game = game_with([[28], [53], [4], [8]], current=0)
    play(room, KIND_SINGLE)      # seat 0
    play(room, KIND_SINGLE)      # seat 1
    assert room.kind_counts[0][KIND_SINGLE] == 1
    assert room.kind_counts[1][KIND_SINGLE] == 1
    assert room.kind_counts[0][KIND_PAIR] == 0
    assert sum(room.kind_counts[2]) == 0


def test_a_pair_is_counted_as_a_pair(model):
    room = make_room(model)
    # seat 0: a pair of aces, seat 1: a pair of 9s (the level rank, so it beats the aces)
    room.game = game_with([[48, 49], [28, 29], [0, 1], [4, 5]], current=0)
    play(room, KIND_PAIR)
    play(room, KIND_PAIR)
    assert room.kind_counts[0][KIND_PAIR] == 1
    assert room.kind_counts[1][KIND_PAIR] == 1
    assert room.kind_counts[0][KIND_SINGLE] == 0


def test_a_pass_is_not_counted(model):
    """过 (a pass) is not a combination."""
    room = make_room(model)
    room.game = game_with([[28], [0], [4], [8]], current=0)
    play(room, KIND_SINGLE)
    play(room, KIND_PASS)
    assert sum(room.kind_counts[1]) == 0
    assert room.leads[1] == 0


def test_the_counts_start_again_with_the_round(model):
    """The card counter describes one round: a new round starts from zero."""
    room = make_room(model)
    room.game = game_with([[28], [0], [4], [8]], current=0)
    play(room, KIND_SINGLE)
    assert room.leads == [1, 0, 0, 0]
    room.reset_play_counts()
    assert room.leads == [0, 0, 0, 0]
    assert all(sum(c) == 0 for c in room.kind_counts)


def test_the_view_carries_the_counts(model):
    """The frontend gets the leads and the kind counts with every state."""
    room = make_room(model)
    room.game = game_with([[28], [0], [4], [8]], current=0)
    play(room, KIND_SINGLE)
    st = room.view(0)
    assert st["leads"] == [1, 0, 0, 0]
    assert st["kind_counts"][0][KIND_SINGLE] == 1
    assert len(st["kind_counts"]) == 4
    assert len(st["kind_counts"][0]) == 12
