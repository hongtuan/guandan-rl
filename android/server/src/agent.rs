//! The AI player: scores every legal move with the network and switches to the exact endgame
//! search near the end of a round (python/guandan/agents.py, GameAgent).
//!
//! The rule layer (guandan_core::rules, see src/rules.rs) breaks the hand into the groups it
//! can be played in and scores every move by the structure it leaves behind. It is mixed
//! with the network's value; how much it may say is the `think` mode of the table.

use guandan_core::cards::{hand_count, Rng};
use guandan_core::endgame::{endgame_choose_full, EndgameCfg};
use guandan_core::fastnet::RolloutCfg;
use guandan_core::features::{encode_action, encode_history, encode_state, ACTION_DIM, HIST_DIM, HIST_LEN, STATE_DIM};
use guandan_core::game::{Game, Phase};
use guandan_core::moves::Move;
use guandan_core::rules::{self, RuleCfg};
use guandan_core::strategy::{self, Reason, StrategyCfg, Verdict, R_ALT, R_FORCED, R_NET, R_RULE, R_SEARCH, R_TRIBUTE};
use guandan_core::treturn;

use crate::net::Net;

/// How much the rule layer may say.
#[derive(Clone, Copy, Debug)]
pub struct RuleSetting {
    /// 0 = the network alone, 1 = the rules alone
    pub weight: f32,
    /// how far the best rule move must be ahead before it is played without the network
    pub hard_margin: f32,
    /// whether the search may be skipped when the rules and the network agree
    pub gate_search: bool,
    /// whether 还贡 (the tribute return) is decided by the rule (treturn::return_choice).
    /// Not a play-strength knob: the search for it needs minutes and never changes the
    /// network's move, so it is on in every mode.
    pub tribute_rule: bool,
}

impl RuleSetting {
    /// The rule layer of a play mode ("fast", "deep", "fused" or "rule").
    pub fn for_think(think: &str) -> RuleSetting {
        match think {
            "fused" => RuleSetting { weight: 0.35, hard_margin: 3.0, gate_search: true, tribute_rule: true },
            "rule" => RuleSetting { weight: 1.0, hard_margin: 0.0, gate_search: true, tribute_rule: true },
            _ => RuleSetting { weight: 0.0, hard_margin: 0.0, gate_search: false, tribute_rule: true },
        }
    }
}

/// The candidate values scaled to 0..1 (all zeros when they are all the same).
fn norm(v: &[f32]) -> Vec<f32> {
    if v.is_empty() {
        return Vec::new();
    }
    let lo = v.iter().cloned().fold(f32::INFINITY, f32::min);
    let hi = v.iter().cloned().fold(f32::NEG_INFINITY, f32::max);
    if hi - lo < 1e-6 {
        return vec![0.0; v.len()];
    }
    v.iter().map(|x| (x - lo) / (hi - lo)).collect()
}

/// The network's value and the rule score of every candidate, mixed.
///
/// Both are scaled to 0..1 first, so `weight` is exactly "how much the rules may say":
/// 0 leaves the network's order untouched, 1 lets the rules decide alone.
fn fuse(q: &[f32], rule: &[f32], weight: f32) -> Vec<f32> {
    if weight <= 0.0 || q.len() != rule.len() {
        return q.to_vec();
    }
    let zq = norm(q);
    let zr = norm(rule);
    zq.iter().zip(zr.iter()).map(|(a, b)| (1.0 - weight) * a + weight * b).collect()
}

/// Legal moves, their q and the state encoding z.
fn scores(net: &Net, g: &Game) -> (Vec<Move>, Vec<f32>, Vec<f32>) {
    let me = g.current;
    let moves = g.legal_moves();
    let mut s = vec![0u8; STATE_DIM];
    let mut h = vec![0u8; HIST_LEN * HIST_DIM];
    encode_state(g, me, &mut s);
    encode_history(g, me, &mut h);
    let mut a = vec![0u8; moves.len() * ACTION_DIM];
    for (k, m) in moves.iter().enumerate() {
        encode_action(g, me, m, &mut a[k * ACTION_DIM..(k + 1) * ACTION_DIM]);
    }
    let z = net.encode_state(&s, &h);
    let q = net.score(&z, &a);
    (moves, q, z)
}

/// [(move, q)] sorted by q descending; q is in units of 3 levels (as in the Python server).
pub fn evaluate(net: &Net, g: &Game) -> Vec<(Move, f32)> {
    let (moves, q, _) = scores(net, g);
    let mut out: Vec<(Move, f32)> = moves.into_iter().zip(q).collect();
    out.sort_by(|x, y| y.1.partial_cmp(&x.1).unwrap_or(std::cmp::Ordering::Equal));
    out
}

/// Endgame search settings: the same as the Python server (agents.py ENDGAME_FAST / _DEEP).
/// The wall-clock budget of a search (the Rust side gives up and keeps the network's move).
/// It sits below the room's AI_THINK_LIMIT on purpose: a search that answers in time is
/// **used**, one that does not is thrown away -- so the budget turns burnt CPU into an
/// answer the AI plays.
const SEARCH_BUDGET: f64 = 25.0;

fn endgame_cfg(deep: bool) -> EndgameCfg {
    let threads = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(2).clamp(1, 4);
    if deep {
        EndgameCfg { cards: 30, worlds: 48, max_nodes: 250_000, prior: 0.25, max_cands: 12, q_gap: 1.0, max_seconds: SEARCH_BUDGET, threads, ..EndgameCfg::default() }
    } else {
        EndgameCfg { cards: 28, worlds: 48, max_nodes: 250_000, prior: 0.25, max_cands: 12, q_gap: 1.2, max_seconds: SEARCH_BUDGET, threads, ..EndgameCfg::default() }
    }
}

/// The network's move alone (no search), with the playing strategy on top.
pub fn choose_net(net: &Net, g: &Game) -> Move {
    let (moves, q, z) = scores(net, g);
    if moves.is_empty() {
        return Move::pass();
    }
    let best = (0..q.len()).max_by(|&a, &b| q[a].partial_cmp(&q[b]).unwrap_or(std::cmp::Ordering::Equal)).unwrap();
    let logits = net.belief_logits(&z);
    let strat = StrategyCfg::default();
    let mut rng = Rng::new(rand::random::<u64>());
    let res = strategy::apply_strategy(g, g.current, &moves, &q, best, logits.as_deref(), &strat, &mut rng);
    moves[res.chosen.min(moves.len() - 1)].clone()
}

/// What the AI decided and why.
#[derive(Clone, Debug)]
pub struct AgentInfo {
    /// "net" (the network's move), "search" (the search improved on it) or "rule".
    pub source: &'static str,
    /// Why the move was played.
    pub reason: Reason,
    /// Why the move the strategy preferred was turned down (when another move was played).
    pub veto: Option<Reason>,
    /// The other moves the strategy looked at: the move, its value and the reason it was
    /// turned down (if it was).
    pub alts: Vec<(Move, f32, Option<Reason>)>,
}

/// The rule layer's move alone (no network, no search): the "rule" play mode.
pub fn choose_rule(g: &Game) -> (Move, AgentInfo) {
    let moves = g.legal_moves();
    if moves.is_empty() {
        return (Move::pass(), AgentInfo { source: R_RULE, reason: Reason::new(R_FORCED), veto: None, alts: Vec::new() });
    }
    let r = rules::evaluate(g, g.current, &moves, &RuleCfg::default(), 0.0);
    let strat = StrategyCfg::default();
    let mut rng = Rng::new(rand::random::<u64>());
    let res = strategy::apply_strategy(g, g.current, &moves, &r.scores, r.chosen, None, &strat, &mut rng);
    let picked = res.chosen.min(moves.len() - 1);
    let mut reason = Reason::new(R_RULE);
    let mut veto = None;
    if picked != r.chosen {
        reason = Reason::new(R_ALT);
        if let Some(Verdict::Veto(rr)) = res.verdicts.get(r.chosen) {
            veto = Some(rr.clone());
        }
    }
    let mut alts = Vec::new();
    let mut order: Vec<usize> = (0..moves.len()).collect();
    order.sort_by(|&a, &b| r.scores[b].partial_cmp(&r.scores[a]).unwrap_or(std::cmp::Ordering::Equal));
    for i in order.into_iter().take(6) {
        if i == picked {
            continue;
        }
        let alt_veto = match res.verdicts.get(i) {
            Some(Verdict::Veto(rr)) => Some(rr.clone()),
            _ => None,
        };
        alts.push((moves[i].clone(), r.scores[i], alt_veto));
    }
    (moves[picked].clone(), AgentInfo { source: R_RULE, reason, veto, alts })
}

/// The network's move, upgraded by:
/// 1. Exact endgame search (`<= 26` / `30` cards) over calibrated + bomb-clustered + SMC worlds.
/// 2. Pure-Rust incremental-LSTM rollout search (+ 18-card exact leaf solver) on close mid-game
///    and tribute-return decisions.
/// 3. The rule layer (guandan_core::rules): the shape of the hand and the price of breaking
///    a bomb, mixed with the network's value.
/// 4. The playing strategy (guandan_core::strategy): do not feed an opponent and do not steal
///    the partner's lead.
///
/// `think` is the play mode of the table: "fast", "deep", "fused" (the rules mixed in) or
/// "rule" (the rules alone, no network at all).
pub fn choose(net: &Net, g: &Game, think: &str) -> Move {
    choose_with_info(net, g, think).0
}

/// The move the AI plays and the reason why.
pub fn choose_with_info(net: &Net, g: &Game, think: &str) -> (Move, AgentInfo) {
    let rl = RuleSetting::for_think(think);
    if rl.weight >= 1.0 {
        // the rules alone: no network, no search
        return choose_rule(g);
    }
    let moves = g.legal_moves();
    if moves.is_empty() {
        return (
            Move::pass(),
            AgentInfo { source: R_NET, reason: Reason::new(R_FORCED), veto: None, alts: Vec::new() },
        );
    }
    // 还贡 (the tribute return): the rule version (treturn::return_choice) returns the
    // smallest card that breaks no bomb / straight / tube / plate, in microseconds. The
    // network's search needs minutes for the same decision and never changes the network's
    // move (measured on six positions), so it is pure burnt CPU and a stall per 还贡.
    if g.phase == Phase::Return && rl.tribute_rule {
        if let Some(mv) = treturn::return_choice(g) {
            return (
                mv,
                AgentInfo { source: R_TRIBUTE, reason: Reason::new(R_TRIBUTE), veto: None, alts: Vec::new() },
            );
        }
    }
    // the rule layer: it does not touch the network, so it is cheap
    let mut rule: Option<rules::RuleVerdict> = None;
    if rl.weight > 0.0 {
        let r = rules::evaluate(g, g.current, &moves, &RuleCfg::default(), rl.hard_margin);
        if let Some(h) = r.hard {
            // the rules are sure enough: play it without asking the network
            let strat = StrategyCfg::default();
            let mut rng = Rng::new(rand::random::<u64>());
            let res = strategy::apply_strategy(g, g.current, &moves, &r.scores, h, None, &strat, &mut rng);
            let picked = res.chosen.min(moves.len() - 1);
            return (
                moves[picked].clone(),
                AgentInfo { source: R_RULE, reason: Reason::new(R_RULE), veto: None, alts: Vec::new() },
            );
        }
        rule = Some(r);
    }
    let (moves, q, z) = scores(net, g);
    if moves.is_empty() {
        return (
            Move::pass(),
            AgentInfo { source: R_NET, reason: Reason::new(R_FORCED), veto: None, alts: Vec::new() },
        );
    }
    let best = (0..q.len()).max_by(|&a, &b| q[a].partial_cmp(&q[b]).unwrap_or(std::cmp::Ordering::Equal)).unwrap();
    let cfg = endgame_cfg(think == "deep");
    let logits = net.belief_logits(&z);
    let mut chosen = best;
    let mut source = R_NET;
    // the score the move is picked by: the network's value, mixed with the rule score
    let mut values = q.clone();
    if let Some(r) = &rule {
        values = fuse(&q, &r.scores, rl.weight);
        let best_rule = (0..values.len()).max_by(|&a, &b| values[a].partial_cmp(&values[b]).unwrap_or(std::cmp::Ordering::Equal)).unwrap();
        chosen = best_rule;
        if chosen != best {
            source = R_RULE;
        }
    }
    // the search is skipped when the rules and the network agree (the search is what costs
    // the CPU)
    let agree = rule.as_ref().map_or(true, |r| r.chosen == chosen);
    if moves.len() > 1 && !(rl.gate_search && agree) {
        let q_levels: Vec<f32> = q.iter().map(|&v| v * 3.0).collect();
        let cl: u32 = g.hands.iter().map(hand_count).sum();
        if g.phase == Phase::Play && cl <= cfg.cards {
            let smc = Some((&net.fast, 2usize, 6usize));
            if let Some(i) = endgame_choose_full(g, best, &cfg, None, logits.as_deref(), Some(&q_levels), 0.25, smc, rand::random::<u64>()) {
                chosen = i;
                source = R_SEARCH;
            }
        } else {
            let has_ora = net.fast.has_oracle();
            let ro_cfg = RolloutCfg {
                min_cards: cfg.cards + 1,
                max_cards: if has_ora { 108 } else { 56 },
                early_cards: 56,
                early_close_gap: if think == "deep" { 0.09 } else { 0.08 },
                // v1.16.1: the same sampled worlds as the Python presets (32 / 40 / 48)
                worlds: if cl > 56 { 32 } else { 40 },
                top_k: if cl > 56 { 3 } else { 4 },
                close_gap: if think == "deep" { 0.12 } else { 0.10 },
                max_cand_gap: 0.45,
                prior: 0.35,
                margin_se: if cl > 56 { 0.85 } else { 0.75 },
                floor: cfg.floor,
                bomb_gamma: 0.25,
                solver_leaf_cards: 20,
                early_oracle_plies: 12,
                early_oracle_blend: 1.0,
                search_return: true,
                return_gap: if think == "deep" { 0.25 } else { 0.20 },
                return_top_k: 4,
                smc_oversample: 2,
                smc_last_k: 6,
                max_seconds: SEARCH_BUDGET,
                threads: cfg.threads,
                ..RolloutCfg::default()
            };
            if let Some(i) = net.fast.rollout_choose(g, best, &q_levels, logits.as_deref(), &ro_cfg, rand::random::<u64>()) {
                chosen = i;
                source = R_SEARCH;
            }
        }
    }
    // the playing strategy on top of the network / the search / the rules
    let strat = StrategyCfg::default();
    let mut rng = Rng::new(rand::random::<u64>());
    let res = strategy::apply_strategy(g, g.current, &moves, &values, chosen, logits.as_deref(), &strat, &mut rng);
    let picked = res.chosen.min(moves.len() - 1);
    let mut reason = match res.verdicts.get(picked) {
        Some(Verdict::Allowed(r)) => r.clone(),
        Some(Verdict::Veto(r)) => r.clone(),
        _ => Reason::new(source),
    };
    let mut veto = None;
    if picked != chosen {
        reason = Reason::new(R_ALT);
        if let Some(Verdict::Veto(r)) = res.verdicts.get(chosen) {
            veto = Some(r.clone());
        }
    }
    // the moves the strategy looked at, best first
    let mut order: Vec<usize> = (0..moves.len()).collect();
    order.sort_by(|&a, &b| values[b].partial_cmp(&values[a]).unwrap_or(std::cmp::Ordering::Equal));
    let mut alts = Vec::new();
    for i in order.into_iter().take(6) {
        if i == picked {
            continue;
        }
        let alt_veto = match res.verdicts.get(i) {
            Some(Verdict::Veto(r)) => Some(r.clone()),
            _ => None,
        };
        alts.push((moves[i].clone(), values[i], alt_veto));
    }
    (moves[picked].clone(), AgentInfo { source, reason, veto, alts })
}

/// The simple rule bot (used if something goes wrong with the network).
pub fn rule_move(g: &Game) -> Move {
    let moves = g.legal_moves();
    if moves.is_empty() {
        return Move::pass();
    }
    let i = guandan_core::bot::rule_choose(g, &moves);
    moves.get(i).cloned().unwrap_or_else(Move::pass)
}
