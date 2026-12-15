"""What the frontend gets about the tribute of the round: who leads after the tribute, and
the big jokers when the tribute was resisted.

The cards that were paid and given back are public (the engine keeps them in the state),
but the cards of the round are not: the big jokers are only sent when the tribute was
resisted, because that is the only moment everybody knows about them.
"""
import pytest

from guandan import _core
from guandan.paths import default_model
from guandan.server.room import Room

pytest.importorskip("numpy")

LEVEL = 7  # the level card is 9, so the wild card (heart 9) is out of the way
BIG_JOKER = 53


@pytest.fixture(scope="module")
def model():
    m = default_model()
    if not m:
        pytest.skip("no model available")
    return m


def make_room(model, seed=4242):
    seats = [{"kind": "ai", "model": model} for _ in range(4)]
    return Room("real", seats, hint_model=model, timeout=0, seed=seed)


def game_with(hands, current=0, tribute=(), anti=False):
    g = _core.Game(1)
    g.set_view([0, 0], 0, LEVEL, hands, current,
                tribute=[tuple(t) for t in tribute], anti_tribute=anti)
    return g


def test_the_payer_of_the_first_card_leads_after_the_tribute(model):
    """单贡: the player who paid is the one who leads after the tribute."""
    room = make_room(model)
    room.game = game_with([[0], [1], [2], [3]], current=3,
                           tribute=[(3, 1, 0, False), (1, 3, 4, True)])
    st = room.view(0)
    assert st["tribute_leader"] == 3, "the player who paid the first card leads"
    assert len(st["tribute"]) == 2, "the card that was paid and the one that came back"


def test_with_two_cards_the_first_payer_leads(model):
    """双贡: the bigger of the two tribute cards was paid first, and its payer leads."""
    room = make_room(model)
    room.game = game_with([[0], [1], [2], [3]], current=3,
                           tribute=[(3, 1, 0, False), (2, 0, 5, False),
                                    (1, 3, 4, True), (0, 2, 8, True)])
    st = room.view(0)
    assert st["tribute_leader"] == 3, "the player who paid the bigger card leads"
    assert len(st["tribute"]) == 4, "two cards paid and two cards given back"


def test_a_round_without_a_tribute_has_no_leader(model):
    room = make_room(model)
    room.game = game_with([[0], [1], [2], [3]], current=0)
    st = room.view(0)
    assert st["tribute_leader"] == -1
    assert st["tribute_jokers"] == []


def test_the_resisted_tribute_shows_the_big_jokers(model):
    """抗贡: the big jokers that stopped the tribute are shown, and their holder leads."""
    room = make_room(model)
    room.game = game_with([[BIG_JOKER], [BIG_JOKER], [0], [1]], current=1, anti=True)
    room.round_leader = 1        # the first-place finisher of the round before
    st = room.view(0)
    assert st["anti_tribute"] is True
    assert st["tribute_leader"] == 1, "the first-place finisher leads"
    assert st["tribute_jokers"] == [{"seat": 0, "count": 1}, {"seat": 1, "count": 1}]


def test_the_big_jokers_stay_hidden_when_the_tribute_was_paid(model):
    """Nobody gets to know where the big jokers are while the round is played."""
    room = make_room(model)
    room.game = game_with([[BIG_JOKER], [1], [2], [3]], current=3,
                           tribute=[(3, 1, 0, False), (1, 3, 4, True)])
    st = room.view(0)
    assert st["tribute_jokers"] == [], "the big jokers are nobody's business"


def test_the_engine_and_the_room_agree_about_the_leader(model):
    """The real engine, a whole round and the tribute that follows it: the player the
    frontend is told about is the one the engine hands the lead to."""
    import random
    rng = random.Random(7)
    for _ in range(6):
        g = _core.Game(rng.getrandbits(48))
        while g.phase == 1:                    # a whole round, at random
            kind, key, cards = rng.choice(g.legal_moves())
            g.apply(kind, key, list(cards))
        g.next_round()                        # the next round starts with the tribute
        room = make_room(model)
        if g.anti_tribute:
            room.round_leader = g.current      # the first-place finisher leads
            assert room.tribute_leader(g) == g.current
            continue
        while g.phase == 0:                   # the cards that come back
            kind, key, cards = rng.choice(g.legal_moves())
            g.apply(kind, key, list(cards))
        assert room.tribute_leader(g) == g.current, "the room names the wrong leader"
