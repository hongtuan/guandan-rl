//! Hand decomposition (理牌) and rule scoring next to the network.
//!
//! The network judges a position, but it does not see the *structure* of the hand: how
//! many hands it takes to empty it, how many lonely cards are stuck in it, whether a move
//! breaks a bomb or a straight flush. This module works that out with plain rules (no
//! network, no search), so that the two can be mixed: the rules give the structure, the
//! network gives the judgement (see `python/guandan/agents.py`).
//!
//! It lives in the core crate, so the Python server, the portable build and the Android
//! server all play by the same rules.
//!
//! The decomposition is greedy (the biggest structures first), not optimal: it only has to
//! be consistent, because the network sees the same hand and can disagree with it.

use crate::cards::*;
use crate::game::{Game, Phase};
use crate::moves::{Kind, Move};

/// One group of a decomposition: cards that can be played as one hand.
#[derive(Clone, Debug)]
pub struct Group {
    pub kind: Kind,
    pub key: u8,
    pub cards: Vec<u8>,
}

/// How a hand can be broken up.
#[derive(Clone, Debug, Default)]
pub struct Decomposition {
    /// the groups, each one a hand that can be played
    pub groups: Vec<Group>,
    /// how many hands it takes to empty the hand (手数)
    pub hands: u8,
    /// how many cards are left alone (孤牌)
    pub dead: u8,
    /// how many bombs the hand holds
    pub bombs: u8,
    /// the biggest bomb, in cards
    pub max_bomb: u8,
    /// how many straight flushes the hand holds
    pub sfs: u8,
}

/// The number of cards of rank `r` in the hand (the wild card counts as the level card).
fn count_rank(h: &Hand, r: u8) -> u8 {
    let mut n = 0;
    for s in 0..4u8 {
        n += h[ctype(r, s) as usize];
    }
    n
}

/// Takes `n` cards of rank `r` out of the hand, preferring the suit with the most copies
/// left (so the duplicates disappear together). `r` must be a real rank (0..13): the jokers
/// are not part of the rank/suit scheme.
fn take_n(h: &mut Hand, r: u8, n: u8) -> Vec<u8> {
    assert!(r < 13, "take_n: the jokers are not ranks");
    let mut out = Vec::with_capacity(n as usize);
    for _ in 0..n {
        let mut best: Option<(u8, u8)> = None; // (copies left, suit)
        for s in 0..4u8 {
            let c = h[ctype(r, s) as usize];
            if c == 0 {
                continue;
            }
            if best.map_or(true, |(bc, _)| c > bc) {
                best = Some((c, s));
            }
        }
        let (_, s) = best.expect("take_n: the hand has no card of that rank");
        let t = ctype(r, s);
        h[t as usize] -= 1;
        out.push(t);
    }
    out
}

/// Takes as many groups of `width` consecutive ranks as the hand allows (`mult` cards of
/// every rank in the group) and puts them into the decomposition.
///
/// `key` of a group is its start position (as in `moves::gen_sequences`): 0 = A low.
fn take_runs(h: &mut Hand, width: u8, mult: u8, kind: Kind, d: &mut Decomposition) {
    let max_start = 14 - width;
    for p in (0..=max_start).rev() {
        loop {
            let mut ok = true;
            for i in 0..width {
                if count_rank(h, seq_rank(p + i)) < mult {
                    ok = false;
                    break;
                }
            }
            if !ok {
                break;
            }
            let mut cards = Vec::with_capacity((width * mult) as usize);
            for i in 0..width {
                cards.extend(take_n(h, seq_rank(p + i), mult));
            }
            d.groups.push(Group { kind, key: p, cards });
        }
    }
}

/// Breaks a hand into the groups it can be played in.
///
/// The order of the groups: the joker bomb, the bombs, the straight flushes, the plates,
/// the tubes, the straight, the full houses, the triples, the pairs and the single cards.
/// The wild card (逢人配) counts as a card of the level rank; it is not used to fill a
/// missing card of a straight (that would need a search over the ways to use it).
pub fn decompose(hand: &Hand, level: u8) -> Decomposition {
    let mut h = *hand;
    let mut d = Decomposition::default();

    // the joker bomb (the four jokers)
    if h[SJ as usize] >= 2 && h[BJ as usize] >= 2 {
        let cards = vec![SJ, SJ, BJ, BJ];
        for &c in &cards {
            h[c as usize] -= 1;
        }
        d.bombs += 1;
        d.max_bomb = 4;
        d.groups.push(Group { kind: Kind::JokerBomb, key: 0, cards });
    }

    // the bombs: four or more cards of one rank
    for r in 0..13u8 {
        let n = count_rank(&h, r);
        if n < 4 {
            continue;
        }
        let mut cards = Vec::with_capacity(n as usize);
        for s in 0..4u8 {
            let t = ctype(r, s);
            for _ in 0..h[t as usize] {
                cards.push(t);
                h[t as usize] -= 1;
            }
        }
        d.bombs += 1;
        d.max_bomb = d.max_bomb.max(cards.len() as u8);
        d.groups.push(Group { kind: Kind::Bomb, key: strength(r, level), cards });
    }

    // the straight flushes, the highest ones first (so the strongest one stays whole)
    for p in (0..=9u8).rev() {
        for s in 0..4u8 {
            let mut cards = Vec::with_capacity(5);
            for i in 0..5u8 {
                let t = ctype(seq_rank(p + i), s);
                if h[t as usize] == 0 {
                    cards.clear();
                    break;
                }
                cards.push(t);
            }
            if cards.len() == 5 {
                for &c in &cards {
                    h[c as usize] -= 1;
                }
                d.sfs += 1;
                d.groups.push(Group { kind: Kind::StraightFlush, key: p, cards });
            }
        }
    }

    // the plates (two triples in a row), the tubes (three pairs in a row), the straights
    take_runs(&mut h, 2, 3, Kind::Plate, &mut d);
    take_runs(&mut h, 3, 2, Kind::Tube, &mut d);
    take_runs(&mut h, 5, 1, Kind::Straight, &mut d);

    // the full houses: a triple and a pair of another rank
    for r in (0..13u8).rev() {
        if count_rank(&h, r) < 3 {
            continue;
        }
        let mut pair = None;
        for q in (0..13u8).rev() {
            if q != r && count_rank(&h, q) >= 2 {
                pair = Some(q);
                break;
            }
        }
        if let Some(q) = pair {
            let mut cards = take_n(&mut h, r, 3);
            cards.extend(take_n(&mut h, q, 2));
            d.groups.push(Group { kind: Kind::FullHouse, key: strength(r, level), cards });
        }
    }

    // the triples
    for r in 0..13u8 {
        if count_rank(&h, r) >= 3 {
            let cards = take_n(&mut h, r, 3);
            d.groups.push(Group { kind: Kind::Triple, key: strength(r, level), cards });
        }
    }

    // the pairs
    for r in 0..13u8 {
        if count_rank(&h, r) >= 2 {
            let cards = take_n(&mut h, r, 2);
            d.groups.push(Group { kind: Kind::Pair, key: strength(r, level), cards });
        }
    }
    if h[SJ as usize] >= 2 {
        let cards = vec![SJ, SJ];
        h[SJ as usize] -= 2;
        d.groups.push(Group { kind: Kind::Pair, key: 14, cards });
    }
    if h[BJ as usize] >= 2 {
        let cards = vec![BJ, BJ];
        h[BJ as usize] -= 2;
        d.groups.push(Group { kind: Kind::Pair, key: 15, cards });
    }

    // the single cards
    for t in 0..54u8 {
        while h[t as usize] > 0 {
            h[t as usize] -= 1;
            let r = rank_of(t);
            d.groups.push(Group { kind: Kind::Single, key: strength(r, level), cards: vec![t] });
        }
    }

    d.hands = d.groups.len() as u8;
    d.dead = d.groups.iter().filter(|g| g.kind == Kind::Single).count() as u8;
    d
}

/// The weights of the rule layer. Every weight is a point; the network's value is mixed
/// with these points (see `python/guandan/agents.py`).
#[derive(Clone, Copy, Debug)]
pub struct RuleCfg {
    /// every hand less in the rest of the hand is worth this much
    pub w_hands: f32,
    /// every lonely card less is worth this much
    pub w_dead: f32,
    /// every bomb card broken costs this much
    pub w_bomb: f32,
    /// every straight-flush card broken costs this much
    pub w_sf: f32,
    /// going out at once is worth this much
    pub w_go_out: f32,
    /// leading with a small card is worth this much (at the biggest card)
    pub w_small_lead: f32,
    /// following with a small card is worth this much
    pub w_small_follow: f32,
    /// keeping the bombs when an opponent is close is worth this much (in addition)
    pub w_keep_bomb: f32,
    /// giving up the lead (passing) costs this much
    pub w_pass: f32,
}

impl Default for RuleCfg {
    fn default() -> Self {
        RuleCfg {
            w_hands: 1.0,
            w_dead: 0.5,
            w_bomb: 0.5,
            w_sf: 0.25,
            w_go_out: 4.0,
            w_small_lead: 0.3,
            w_small_follow: 0.2,
            w_keep_bomb: 1.0,
            w_pass: 1.5,
        }
    }
}

/// Whether one of the opponents is close to going out (then the bombs are worth keeping).
fn opponent_close(g: &Game, me: u8) -> bool {
    for step in 1..4u8 {
        let o = (me + step) & 3;
        if crate::game::team(o) == crate::game::team(me) || g.finished.contains(&o) {
            continue;
        }
        if hand_count(&g.hands[o as usize]) <= 6 {
            return true;
        }
    }
    false
}

/// How many cards of the groups of that kind the move breaks (the group played as a whole
/// is not broken).
fn broken_cards(groups: &[Group], mv: &Move, kind: Kind) -> u8 {
    let mut n = 0;
    for g in groups {
        if g.kind != kind {
            continue;
        }
        let inside = g.cards.iter().filter(|c| mv.cards.contains(c)).count();
        if inside == g.cards.len() {
            continue; // the group is played as a whole
        }
        n += inside as u8;
    }
    n
}

/// The rule score of one candidate move (the bigger the better).
///
/// The score is about the *structure* of the hand that is left: how many hands it takes
/// to empty it, how many lonely cards are stuck in it, and what the move breaks.
pub fn score_move(g: &Game, me: u8, mv: &Move, before: &Decomposition, cfg: &RuleCfg) -> f32 {
    let mut hand = g.hands[me as usize];
    for &c in &mv.cards {
        if hand[c as usize] > 0 {
            hand[c as usize] -= 1;
        }
    }
    let after = decompose(&hand, g.level);
    let mut s = 0.0;
    s -= cfg.w_hands * after.hands as f32;
    s -= cfg.w_dead * after.dead as f32;
    if after.hands == 0 {
        s += cfg.w_go_out;
    }
    let w_bomb = if opponent_close(g, me) { cfg.w_bomb * (1.0 + cfg.w_keep_bomb) } else { cfg.w_bomb };
    s -= w_bomb * broken_cards(&before.groups, mv, Kind::Bomb) as f32;
    s -= cfg.w_sf * broken_cards(&before.groups, mv, Kind::StraightFlush) as f32;
    // small cards first (a bomb is not a small card)
    if !mv.is_bomb() && !mv.is_pass() && mv.kind != Kind::Tribute {
        let small = (1.0 - mv.key as f32 / 16.0).max(0.0);
        if g.is_leading() {
            s += cfg.w_small_lead * small;
        } else {
            s += cfg.w_small_follow * small;
        }
    }
    s
}

/// What the rule layer thinks of the candidate moves.
#[derive(Clone, Debug)]
pub struct RuleVerdict {
    /// the rule score of every candidate (same order as the moves)
    pub scores: Vec<f32>,
    /// the move the rules would play
    pub chosen: usize,
    /// how far the best move is ahead of the second best
    pub confidence: f32,
    /// the move the rules are sure enough about to play without asking the network
    pub hard: Option<usize>,
    /// how many hands the hand takes (手数)
    pub hands: u8,
    /// how many lonely cards the hand has (孤牌)
    pub dead: u8,
}

/// Scores every candidate move with the rules.
///
/// `hard_margin` is how far the best move must be ahead of the second best before the
/// rules play it without the network (0 = never).
pub fn evaluate(g: &Game, me: u8, moves: &[Move], cfg: &RuleCfg, hard_margin: f32) -> RuleVerdict {
    let mut scores = vec![0.0f32; moves.len()];
    if moves.is_empty() {
        return RuleVerdict { scores, chosen: 0, confidence: 0.0, hard: None, hands: 0, dead: 0 };
    }
    let before = decompose(&g.hands[me as usize], g.level);

    if g.phase == Phase::Return {
        // the tribute: give back the smallest card
        let mut best = f32::NEG_INFINITY;
        let mut chosen = 0usize;
        for (i, mv) in moves.iter().enumerate() {
            let s = -(mv.key as f32);
            scores[i] = s;
            if s > best {
                best = s;
                chosen = i;
            }
        }
        return RuleVerdict {
            scores,
            chosen,
            confidence: f32::INFINITY,
            hard: Some(chosen),
            hands: before.hands,
            dead: before.dead,
        };
    }

    let mut best = f32::NEG_INFINITY;
    let mut best_i = 0usize;
    let mut second = f32::NEG_INFINITY;
    let mut pass_i: Option<usize> = None;
    for (i, mv) in moves.iter().enumerate() {
        if mv.is_pass() {
            pass_i = Some(i);
            scores[i] = f32::NEG_INFINITY;
            continue;
        }
        let s = score_move(g, me, mv, &before, cfg);
        scores[i] = s;
        if s > best {
            second = best;
            best = s;
            best_i = i;
        } else if s > second {
            second = s;
        }
    }
    // giving up the lead: the pass is worth the best move minus its price
    if let Some(i) = pass_i {
        if best.is_finite() {
            scores[i] = best - cfg.w_pass;
            if scores[i] > best {
                best = scores[i];
                best_i = i;
            }
        }
    }
    let confidence = if second.is_finite() { best - second } else { f32::INFINITY };
    let hard = if hard_margin > 0.0 && confidence >= hard_margin { Some(best_i) } else { None };
    RuleVerdict { scores, chosen: best_i, confidence, hard, hands: before.hands, dead: before.dead }
}

/// The move the rules would play (no network, no search).
pub fn rule_choose(g: &Game, moves: &[Move], cfg: &RuleCfg) -> usize {
    evaluate(g, g.current, moves, cfg, 0.0).chosen
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::game::Rules;

    const LEVEL: u8 = 7; // the level card is 9, so the wild card (heart 9) is out of the way

    fn hand_of(cards: &[u8]) -> Hand {
        hand_from_cards(cards)
    }

    #[test]
    fn a_hand_of_pairs_becomes_pairs() {
        // 2 2 9 9 -> two pairs (the ranks are not in a row)
        let h = hand_of(&[0, 1, 32, 33]);
        let d = decompose(&h, LEVEL);
        assert_eq!(d.hands, 2);
        assert_eq!(d.dead, 0);
        assert_eq!(d.groups.len(), 2);
        assert!(d.groups.iter().all(|g| g.kind == Kind::Pair));
    }

    #[test]
    fn five_ranks_make_a_straight() {
        // 2 3 4 5 6 in five different suits -> one straight
        let h = hand_of(&[0, 5, 10, 15, 16]);
        let d = decompose(&h, LEVEL);
        assert_eq!(d.hands, 1);
        assert_eq!(d.dead, 0);
        assert_eq!(d.groups[0].kind, Kind::Straight);
    }

    #[test]
    fn two_copies_of_five_ranks_make_two_straights() {
        // 2 2 3 3 4 4 5 5 6 6 -> two straights, not five pairs
        let mut cards = Vec::new();
        for r in 0..5u8 {
            cards.push(ctype(r, 0));
            cards.push(ctype(r, 1));
        }
        let h = hand_of(&cards);
        let d = decompose(&h, LEVEL);
        assert_eq!(d.hands, 2, "expected two straights, got {:?}", d.groups);
        assert_eq!(d.dead, 0);
    }

    #[test]
    fn three_ranks_of_two_make_a_tube() {
        // 2 2 3 3 4 4 -> one tube (three pairs in a row)
        let h = hand_of(&[0, 1, 4, 5, 8, 9]);
        let d = decompose(&h, LEVEL);
        assert_eq!(d.hands, 1);
        assert_eq!(d.groups[0].kind, Kind::Tube);
    }

    #[test]
    fn four_of_a_rank_make_a_bomb() {
        // 5 5 5 5 -> one bomb
        let h = hand_of(&[8, 9, 10, 11]);
        let d = decompose(&h, LEVEL);
        assert_eq!(d.hands, 1);
        assert_eq!(d.bombs, 1);
        assert_eq!(d.max_bomb, 4);
        assert_eq!(d.groups[0].kind, Kind::Bomb);
    }

    #[test]
    fn a_lonely_card_is_dead() {
        // 2 3 4 5 6 (a straight) + a lonely queen
        let h = hand_of(&[0, 4, 8, 12, 16, 44]);
        let d = decompose(&h, LEVEL);
        assert_eq!(d.hands, 2);
        assert_eq!(d.dead, 1);
    }

    #[test]
    fn a_straight_flush_is_its_own_group() {
        // 2 3 4 5 6 in spades
        let h = hand_of(&[0, 4, 8, 12, 16]);
        let d = decompose(&h, LEVEL);
        assert_eq!(d.sfs, 1);
        assert_eq!(d.groups[0].kind, Kind::StraightFlush);
    }

    #[test]
    fn two_jokers_are_a_pair() {
        // two small jokers -> a pair (they are not a rank of their own)
        let h = hand_of(&[SJ, SJ, 0, 4]);
        let d = decompose(&h, LEVEL);
        assert_eq!(d.hands, 3);           // the pair of jokers and two loose cards
        assert_eq!(d.dead, 2);
        assert!(d.groups.iter().any(|g| g.kind == Kind::Pair && g.key == 14));
    }

    #[test]
    fn the_four_jokers_are_the_joker_bomb() {
        let h = hand_of(&[SJ, SJ, BJ, BJ, 0]);
        let d = decompose(&h, LEVEL);
        assert_eq!(d.bombs, 1);
        assert_eq!(d.hands, 2);
        assert_eq!(d.groups[0].kind, Kind::JokerBomb);
    }

    #[test]
    fn the_score_prefers_the_move_that_empties_the_hand() {
        let mut g = Game::new(7, Rules::default());
        g.level = LEVEL;
        g.hands[0] = hand_of(&[0, 5, 10, 15, 16]);
        g.dealt[0] = g.hands[0];
        g.current = 0;
        g.phase = Phase::Play;
        let moves = g.legal_moves();
        let straight = moves.iter().position(|m| m.kind == Kind::Straight).unwrap();
        let one = moves.iter().position(|m| m.kind == Kind::Single).unwrap();
        let cfg = RuleCfg::default();
        let before = decompose(&g.hands[0], g.level);
        let s_straight = score_move(&g, 0, &moves[straight], &before, &cfg);
        let s_single = score_move(&g, 0, &moves[one], &before, &cfg);
        assert!(s_straight > s_single, "the straight empties the hand: {s_straight} vs {s_single}");
    }

    #[test]
    fn breaking_a_bomb_costs_more_than_keeping_it() {
        let mut g = Game::new(7, Rules::default());
        g.level = LEVEL;
        // a bomb of 5s and a single queen
        g.hands[0] = hand_of(&[8, 9, 10, 11, 44]);
        g.dealt[0] = g.hands[0];
        g.current = 0;
        g.phase = Phase::Play;
        let moves = g.legal_moves();
        let triple = moves.iter().position(|m| m.kind == Kind::Triple).unwrap();
        let single = moves.iter().position(|m| m.kind == Kind::Single && m.cards == vec![44]).unwrap();
        let cfg = RuleCfg::default();
        let before = decompose(&g.hands[0], g.level);
        let s_triple = score_move(&g, 0, &moves[triple], &before, &cfg);
        let s_single = score_move(&g, 0, &moves[single], &before, &cfg);
        assert!(s_single > s_triple, "the bomb should stay whole: {s_single} vs {s_triple}");
    }

    #[test]
    fn the_rules_choose_the_smallest_tribute() {
        let mut g = Game::new(7, Rules::default());
        g.level = LEVEL;
        g.hands[0] = hand_of(&[0, 4, 8]);  // 2 3 4
        g.dealt[0] = g.hands[0];
        g.current = 0;
        g.phase = Phase::Return;
        let moves = g.legal_moves();
        let i = rule_choose(&g, &moves, &RuleCfg::default());
        assert_eq!(moves[i].cards[0], 0, "the 2 should be given back");
    }

    #[test]
    fn the_verdict_reports_a_confident_move() {
        let mut g = Game::new(7, Rules::default());
        g.level = LEVEL;
        g.hands[0] = hand_of(&[0, 5, 10, 15, 16]);
        g.dealt[0] = g.hands[0];
        g.current = 0;
        g.phase = Phase::Play;
        let moves = g.legal_moves();
        let v = evaluate(&g, 0, &moves, &RuleCfg::default(), 0.0);
        assert_eq!(v.chosen, moves.iter().position(|m| m.kind == Kind::Straight).unwrap());
        assert!(v.hard.is_none(), "no hard move without a margin");
        let v2 = evaluate(&g, 0, &moves, &RuleCfg::default(), 0.5);
        assert_eq!(v2.hard, Some(v2.chosen));
    }
}
