//! Playing-strategy rules on top of the network's (or the search's) choice.
//!
//! Two rules the human player asked for:
//!
//! 1. *Do not feed the opponent*: do not play a combination with as many cards as an
//!    opponent has left. The opponent can answer it with the same type and go out at
//!    once, which ends the round in their favour. The exception is a type the opponent
//!    most likely cannot beat: the network's belief about the hidden hands is sampled a
//!    few times and the move is allowed when the opponent can hardly ever answer it.
//! 2. *Do not steal the partner's lead* (谁打谁收): do not beat the partner's play
//!    unless taking over wins at once (the move goes out, which is the best place) or
//!    plays off the cards that cannot be combined anyway.
//!
//! The rules only use what a player may know: the number of cards every player has left
//! is public, and the belief about the hidden hands comes from the network's belief head,
//! which sees the same information as the player.

use crate::cards::{hand_count, Rng};
use crate::game::{team, Game, Phase};
use crate::moves::{legal_moves, Move};

/// The network's own first choice.
pub const R_NET: &str = "net";
/// The search improved on the network.
pub const R_SEARCH: &str = "search";
/// The strategy replaced the network's / the search's choice.
pub const R_ALT: &str = "alt";
/// The rule layer (see `rules.rs`) chose the move.
pub const R_RULE: &str = "rule";
/// The 还贡 card was chosen by the rule (see `treturn.rs`).
pub const R_TRIBUTE: &str = "tribute";
/// Rule 1: the move has as many cards as an opponent has left.
pub const R_AVOID_FEED: &str = "avoid_feed";
/// Rule 1 exception: the opponent most likely cannot beat this type.
pub const R_SAFE_TYPE: &str = "safe_type";
/// Rule 2: the partner played, so let them collect the trick.
pub const R_PARTNER: &str = "partner";
/// Rule 2 exception: taking over goes out at once (the best place).
pub const R_PARTNER_GO: &str = "partner_go";
/// Rule 2 exception: taking over plays off the cards that cannot be combined anyway.
pub const R_PARTNER_CLEAN: &str = "partner_clean";
/// There was only one move to make.
pub const R_FORCED: &str = "forced";

/// Why the AI played a move, or why it did not.
#[derive(Clone, Debug, PartialEq)]
pub struct Reason {
    /// A machine code (see the `R_*` constants).
    pub code: &'static str,
    /// The seat the reason is about (the opponent, the partner).
    pub seat: Option<u8>,
    /// The number of cards the reason is about.
    pub count: Option<u8>,
    /// The type of the move the reason is about.
    pub kind: Option<u8>,
    /// How sure the AI is, in percent (e.g. how often the opponent could answer).
    pub percent: Option<u8>,
}

impl Reason {
    pub fn new(code: &'static str) -> Reason {
        Reason { code, seat: None, count: None, kind: None, percent: None }
    }
}

/// What the strategy thinks of one candidate move.
#[derive(Clone, Debug, PartialEq)]
pub enum Verdict {
    /// Nothing stands in the way of this move.
    Ok,
    /// The move may be played, but the reason is worth telling the player.
    Allowed(Reason),
    /// The move must not be played.
    Veto(Reason),
}

/// Settings of the playing strategy.
#[derive(Clone, Copy, Debug)]
pub struct StrategyCfg {
    /// Rule 1: do not play a type with as many cards as an opponent has left.
    pub avoid_feed: bool,
    /// Rule 2: do not beat the partner.
    pub partner_rule: bool,
    /// Belief worlds sampled to judge "the opponent cannot beat this type".
    pub worlds: usize,
    /// The move is allowed when the opponent can beat it in at most this share of the worlds.
    pub beat_frac_max: f32,
    /// The floor weight of the belief sampling (every player stays possible).
    pub floor: f32,
}

impl Default for StrategyCfg {
    fn default() -> Self {
        StrategyCfg { avoid_feed: true, partner_rule: true, worlds: 6, beat_frac_max: 0.25, floor: 0.02 }
    }
}

/// The outcome of the strategy: which move to play and what it thought of the others.
#[derive(Clone, Debug)]
pub struct StrategyResult {
    /// The index of the chosen move (into the moves the caller passed in).
    pub chosen: usize,
    /// The verdict of every move (in the order the caller passed them in).
    pub verdicts: Vec<Verdict>,
}

impl StrategyResult {
    /// The reason of a move, if it has one.
    pub fn reason(&self, i: usize) -> Option<&Reason> {
        match self.verdicts.get(i) {
            Some(Verdict::Allowed(r)) | Some(Verdict::Veto(r)) => Some(r),
            _ => None,
        }
    }

    /// The moves that were turned down, with the reason.
    pub fn vetoed(&self) -> impl Iterator<Item = (usize, &Reason)> {
        self.verdicts.iter().enumerate().filter_map(|(i, v)| match v {
            Verdict::Veto(r) => Some((i, r)),
            _ => None,
        })
    }
}

/// Play the move the strategy allows: the preferred one (the search's or the network's) if
/// the strategy does not object, otherwise the best of the remaining moves.
pub fn apply_strategy(
    g: &Game,
    me: u8,
    moves: &[Move],
    values: &[f32],
    preferred: usize,
    belief: Option<&[f32]>,
    cfg: &StrategyCfg,
    rng: &mut Rng,
) -> StrategyResult {
    let n = moves.len();
    if n == 0 {
        return StrategyResult { chosen: 0, verdicts: Vec::new() };
    }
    let mut ctx = Ctx { g, me, belief, cfg, rng, worlds: None };
    let mut verdicts = Vec::with_capacity(n);
    for mv in moves {
        verdicts.push(ctx.judge(mv));
    }
    let preferred = preferred.min(n - 1);
    let chosen = match verdicts[preferred] {
        Verdict::Veto(_) => {
            // the best of the moves that are still allowed
            let mut best: Option<usize> = None;
            for (i, v) in verdicts.iter().enumerate() {
                if i == preferred || matches!(v, Verdict::Veto(_)) {
                    continue;
                }
                if best.map_or(true, |b| values[i] > values[b]) {
                    best = Some(i);
                }
            }
            match best {
                Some(b) => b,
                // everything is turned down: the best one has to be played after all
                None => (0..n)
                    .filter(|&i| !matches!(verdicts[i], Verdict::Veto(_)))
                    .max_by(|&a, &b| values[a].partial_cmp(&values[b]).unwrap_or(std::cmp::Ordering::Equal))
                    .unwrap_or(preferred),
            }
        }
        _ => preferred,
    };
    StrategyResult { chosen, verdicts }
}

/// The work space of one decision: the sampled worlds and the hard cards are worked out once
/// and then used for every candidate.
struct Ctx<'a> {
    g: &'a Game,
    me: u8,
    belief: Option<&'a [f32]>,
    cfg: &'a StrategyCfg,
    rng: &'a mut Rng,
    /// the worlds sampled from the belief about the hidden hands
    worlds: Option<Vec<Game>>,
}

impl Ctx<'_> {
    /// What the strategy thinks of one move.
    fn judge(&mut self, mv: &Move) -> Verdict {
        if mv.is_pass() || self.g.phase != Phase::Play {
            return Verdict::Ok;
        }
        if self.cfg.partner_rule {
            if let Some(v) = self.partner_verdict(mv) {
                return v;
            }
        }
        if self.cfg.avoid_feed {
            if let Some(v) = self.avoid_feed_verdict(mv) {
                return v;
            }
        }
        Verdict::Ok
    }

    /// Rule 2: do not beat the partner (谁打谁收).
    fn partner_verdict(&mut self, mv: &Move) -> Option<Verdict> {
        let g = self.g;
        let last = g.last_move.as_ref()?;
        let mate = g.last_player;
        if mate == self.me || team(mate) != team(self.me) {
            return None; // the partner did not play the last card
        }
        if !mv.beats(last) {
            return None; // not beating the partner (the pass)
        }
        let mut reason = Reason::new(R_PARTNER);
        reason.seat = Some(mate);
        reason.count = Some(mv.cards.len() as u8);
        reason.kind = Some(mv.kind as u8);
        let mine = hand_count(&g.hands[self.me as usize]);
        if mv.cards.len() as u32 >= mine {
            // taking over goes out at once: that is the best place in the round
            let mut r = Reason::new(R_PARTNER_GO);
            r.seat = reason.seat;
            r.count = reason.count;
            r.kind = reason.kind;
            return Some(Verdict::Allowed(r));
        }
        if self.cleans_up(mv) {
            // taking over plays off the cards that cannot be combined anyway
            let mut r = Reason::new(R_PARTNER_CLEAN);
            r.seat = reason.seat;
            r.count = reason.count;
            r.kind = reason.kind;
            return Some(Verdict::Allowed(r));
        }
        Some(Verdict::Veto(reason))
    }

    /// Rule 1: do not play a type with as many cards as an opponent has left.
    fn avoid_feed_verdict(&mut self, mv: &Move) -> Option<Verdict> {
        let g = self.g;
        let k = mv.cards.len() as u32;
        if k == 0 {
            return None;
        }
        let mine = hand_count(&g.hands[self.me as usize]);
        if k >= mine {
            return None; // the move goes out: going out first is the best place
        }
        let opps = risky_opponents(g, self.me, k);
        if opps.is_empty() {
            return None;
        }
        let mut reason = Reason::new(R_AVOID_FEED);
        reason.seat = Some(opps[0]);
        reason.count = Some(k as u8);
        reason.kind = Some(mv.kind as u8);
        if self.belief.is_some() {
            let pct = self.beat_percent(&opps, mv);
            reason.percent = Some(pct);
            if pct as f32 <= self.cfg.beat_frac_max * 100.0 {
                // the opponent most likely cannot beat this type
                let mut r = Reason::new(R_SAFE_TYPE);
                r.seat = reason.seat;
                r.count = reason.count;
                r.kind = reason.kind;
                r.percent = Some(100 - pct);
                return Some(Verdict::Allowed(r));
            }
        }
        Some(Verdict::Veto(reason))
    }

    /// Whether the move leaves the player without a single card that cannot be combined.
    fn cleans_up(&mut self, mv: &Move) -> bool {
        let mut hand = self.g.hands[self.me as usize];
        for &c in &mv.cards {
            if hand[c as usize] > 0 {
                hand[c as usize] -= 1;
            }
        }
        if hand_count(&hand) == 0 {
            return false; // going out is the other exception
        }
        hard_cards(&hand, self.g.level).is_empty()
    }

    /// How often (in percent of the sampled worlds) one of the opponents can beat the move.
    fn beat_percent(&mut self, opps: &[u8], mv: &Move) -> u8 {
        if self.worlds.is_none() {
            let worlds = self.cfg.worlds.max(1);
            let mut sampled = Vec::with_capacity(worlds);
            if let Some(lg) = self.belief {
                for _ in 0..worlds {
                    sampled.push(self.g.determinize_belief(self.me, lg, self.cfg.floor, self.rng));
                }
            }
            self.worlds = Some(sampled);
        }
        let worlds = self.worlds.as_ref().unwrap();
        if worlds.is_empty() {
            return 100;
        }
        let mut can = 0u32;
        for w in worlds {
            let beaten = opps.iter().any(|&o| {
                legal_moves(&w.hands[o as usize], w.level, Some(mv)).iter().any(|m| m.beats(mv))
            });
            if beaten {
                can += 1;
            }
        }
        ((can * 100 + worlds.len() as u32 / 2) / worlds.len() as u32) as u8
    }
}

/// The cards of a hand that cannot be part of any combination (the hard ones to get rid of).
fn hard_cards(hand: &[u8; 54], level: u8) -> Vec<u8> {
    let all = legal_moves(hand, level, None);
    let mut combined = [false; 54];
    for m in &all {
        if m.cards.len() >= 2 {
            for &c in &m.cards {
                combined[c as usize] = true;
            }
        }
    }
    let mut out = Vec::new();
    for t in 0..54usize {
        for _ in 0..hand[t] {
            if !combined[t] {
                out.push(t as u8);
            }
        }
    }
    out
}

/// The opponents that have exactly `k` cards left.
fn risky_opponents(g: &Game, me: u8, k: u32) -> Vec<u8> {
    let mut out = Vec::new();
    for step in 1..4u8 {
        let o = (me + step) & 3;
        if team(o) == team(me) {
            continue;  // the partner is not an opponent
        }
        if g.finished.contains(&o) {
            continue;
        }
        if hand_count(&g.hands[o as usize]) == k {
            out.push(o);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cards::*;
    use crate::game::Rules;

    /// The card types of a straight 2-6 in spades (rank * 4 + suit).
    const STRAIGHT: [u8; 5] = [0, 4, 8, 12, 16];
    /// A level of 8, so that the wild card (heart 8) is out of the way.
    const LEVEL: u8 = 7;

    fn game_with(hands: [&[u8]; 4], current: u8) -> Game {
        let mut g = Game::new(7, Rules::default());
        for (i, h) in hands.iter().enumerate() {
            let mut hand = [0u8; 54];
            for &c in *h {
                hand[c as usize] += 1;
            }
            g.hands[i] = hand;
            g.dealt[i] = hand;
        }
        g.level = LEVEL;
        g.current = current;
        g.phase = Phase::Play;
        g
    }

    #[test]
    fn feed_rule_vetoes_a_move_the_opponent_can_copy() {
        // seat 0 has seven cards, seat 2 (the opponent) has five: a five-card type would be
        // answered with the same type and the opponent would go out.
        let h0 = [0u8, 4, 8, 12, 16, 20, 24];
        let h1 = [32u8, 33, 34, 35, 36, 37, 38];
        let h2 = [40u8, 41, 42, 43, 44];
        let h3 = [48u8, 49, 50, 51, 52];
        let g = game_with([&h0, &h1, &h2, &h3], 0);
        let mv = Move::new(crate::moves::Kind::Straight, 0, STRAIGHT.to_vec());
        let mut rng = Rng::new(1);
        let res = apply_strategy(&g, 0, &[mv], &[1.0], 0, None, &StrategyCfg::default(), &mut rng);
        assert!(matches!(res.verdicts[0], Verdict::Veto(_)));
        assert_eq!(res.chosen, 0);  // nothing else to play
    }

    #[test]
    fn feed_rule_keeps_a_move_of_another_size() {
        // the opponents have four cards: a five-card type cannot be answered with the same type
        let h0 = [0u8, 4, 8, 12, 16, 20, 24];
        let h1 = [32u8, 33, 34, 35];
        let h2 = [40u8, 41, 42, 43];
        let h3 = [48u8, 49, 50, 51];
        let g = game_with([&h0, &h1, &h2, &h3], 0);
        let mv = Move::new(crate::moves::Kind::Straight, 0, STRAIGHT.to_vec());
        let mut rng = Rng::new(1);
        let res = apply_strategy(&g, 0, &[mv], &[1.0], 0, None, &StrategyCfg::default(), &mut rng);
        assert!(matches!(res.verdicts[0], Verdict::Ok));
    }

    #[test]
    fn feed_rule_does_not_fire_when_the_move_goes_out() {
        let h0 = STRAIGHT;
        let h1 = [32u8, 33, 34, 35, 36, 37, 38];
        let h2 = [40u8, 41, 42, 43, 44];
        let h3 = [48u8, 49, 50, 51, 52];
        let g = game_with([&h0, &h1, &h2, &h3], 0);
        let mv = Move::new(crate::moves::Kind::Straight, 0, STRAIGHT.to_vec());
        let mut rng = Rng::new(1);
        let res = apply_strategy(&g, 0, &[mv], &[1.0], 0, None, &StrategyCfg::default(), &mut rng);
        assert!(matches!(res.verdicts[0], Verdict::Ok));
    }

    #[test]
    fn partner_rule_vetoes_beating_the_partner() {
        // seat 0 follows seat 2 (its partner): a single must not be beaten, because one lonely
        // card of its own is not worth taking the lead away from the partner.
        let h0 = [0u8, 1];  // a pair of 2s
        let h1 = [32u8, 33];
        let h2 = [40u8, 41];
        let h3 = [48u8, 49];
        let mut g = game_with([&h0, &h1, &h2, &h3], 0);
        g.last_move = Some(Move::new(crate::moves::Kind::Single, 3, vec![40]));
        g.last_player = 2;
        let mv = Move::new(crate::moves::Kind::Single, 8, vec![0]);
        let mut rng = Rng::new(1);
        let res = apply_strategy(&g, 0, &[mv], &[1.0], 0, None, &StrategyCfg::default(), &mut rng);
        match &res.verdicts[0] {
            Verdict::Veto(r) => assert_eq!(r.code, R_PARTNER),
            other => panic!("expected a veto, got {:?}", other),
        }
    }

    #[test]
    fn partner_rule_lets_the_partner_lead_to_an_opponent() {
        // seat 0 follows seat 1 (the opponent): beating them is fine
        let h0 = [0u8, 1];
        let h1 = [32u8, 33];
        let h2 = [40u8, 41];
        let h3 = [48u8, 49];
        let mut g = game_with([&h0, &h1, &h2, &h3], 0);
        g.last_move = Some(Move::new(crate::moves::Kind::Single, 3, vec![32]));
        g.last_player = 1;
        let mv = Move::new(crate::moves::Kind::Single, 8, vec![0]);
        let mut rng = Rng::new(1);
        let res = apply_strategy(&g, 0, &[mv], &[1.0], 0, None, &StrategyCfg::default(), &mut rng);
        assert!(matches!(res.verdicts[0], Verdict::Ok));
    }

    #[test]
    fn partner_rule_allows_going_out() {
        let h0 = [0u8];
        let h1 = [32u8, 33];
        let h2 = [40u8, 41];
        let h3 = [48u8, 49];
        let mut g = game_with([&h0, &h1, &h2, &h3], 0);
        g.last_move = Some(Move::new(crate::moves::Kind::Single, 3, vec![40]));
        g.last_player = 2;
        let mv = Move::new(crate::moves::Kind::Single, 8, vec![0]);
        let mut rng = Rng::new(1);
        let res = apply_strategy(&g, 0, &[mv], &[1.0], 0, None, &StrategyCfg::default(), &mut rng);
        match &res.verdicts[0] {
            Verdict::Allowed(r) => assert_eq!(r.code, R_PARTNER_GO),
            other => panic!("expected an allowance, got {:?}", other),
        }
    }

    #[test]
    fn the_pass_is_never_vetoed() {
        let h0 = [0u8, 1];
        let h1 = [32u8, 33];
        let h2 = [40u8, 41];
        let h3 = [48u8, 49];
        let mut g = game_with([&h0, &h1, &h2, &h3], 0);
        g.last_move = Some(Move::new(crate::moves::Kind::Single, 3, vec![40]));
        g.last_player = 2;
        let mut rng = Rng::new(1);
        let res = apply_strategy(&g, 0, &[Move::pass()], &[1.0], 0, None, &StrategyCfg::default(), &mut rng);
        assert!(matches!(res.verdicts[0], Verdict::Ok));
    }

    #[test]
    fn a_vetoed_move_gives_way_to_the_next_best_one() {
        let h0 = [0u8, 4, 8, 12, 16, 20, 24];
        let h1 = [32u8, 33, 34, 35, 36, 37, 38];
        let h2 = [40u8, 41, 42, 43, 44];
        let h3 = [48u8, 49, 50, 51, 52];
        let g = game_with([&h0, &h1, &h2, &h3], 0);
        let five = Move::new(crate::moves::Kind::Straight, 0, STRAIGHT.to_vec());
        let one = Move::new(crate::moves::Kind::Single, 4, vec![0]);
        let mut rng = Rng::new(1);
        // the five-card straight is preferred, but the single is not
        let res = apply_strategy(&g, 0, &[five, one], &[2.0, 1.0], 0, None, &StrategyCfg::default(), &mut rng);
        assert_eq!(res.chosen, 1);
        assert!(matches!(res.verdicts[0], Verdict::Veto(_)));
    }

    #[test]
    fn hard_cards_are_the_ones_that_cannot_be_combined() {
        let mut hand = [0u8; 54];
        for &c in &STRAIGHT {  // a straight of five
            hand[c as usize] += 1;
        }
        hand[40] += 1;  // a lonely card (queen of spades)
        hand[44] += 1;  // another lonely card (king of spades)
        let hard = hard_cards(&hand, LEVEL);
        assert_eq!(hard.len(), 2);
        assert!(hard.contains(&40) && hard.contains(&44));
    }
}
