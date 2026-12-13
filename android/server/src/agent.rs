//! The AI player: scores every legal move with the network and switches to the exact endgame
//! search near the end of a round (python/guandan/agents.py, GameAgent).

use guandan_core::cards::{hand_count, Rng};
use guandan_core::endgame::{endgame_choose_full, EndgameCfg};
use guandan_core::fastnet::RolloutCfg;
use guandan_core::features::{encode_action, encode_history, encode_state, ACTION_DIM, HIST_DIM, HIST_LEN, STATE_DIM};
use guandan_core::game::{Game, Phase};
use guandan_core::moves::Move;
use guandan_core::strategy::{self, Reason, StrategyCfg, Verdict, R_ALT, R_FORCED, R_NET, R_SEARCH};

use crate::net::Net;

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
fn endgame_cfg(deep: bool) -> EndgameCfg {
    let threads = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(2).clamp(1, 4);
    if deep {
        EndgameCfg { cards: 30, worlds: 48, max_nodes: 250_000, prior: 0.25, max_cands: 12, q_gap: 1.0, threads, ..EndgameCfg::default() }
    } else {
        EndgameCfg { cards: 28, worlds: 48, max_nodes: 250_000, prior: 0.25, max_cands: 12, q_gap: 1.2, threads, ..EndgameCfg::default() }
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

/// What the AI decided and why (the table shows it in the teaching view).
#[derive(Clone, Debug)]
pub struct AgentInfo {
    /// "net" (the network's move) or "search" (the search improved on it).
    pub source: &'static str,
    /// Why the move was played.
    pub reason: Reason,
    /// Why the move the strategy preferred was turned down (when another move was played).
    pub veto: Option<Reason>,
    /// The other moves the strategy looked at: the move, its value and the reason it was
    /// turned down (if it was).
    pub alts: Vec<(Move, f32, Option<Reason>)>,
}

/// The network's move, upgraded by:
/// 1. Exact endgame search (`<= 26` / `30` cards) over calibrated + bomb-clustered + SMC worlds.
/// 2. Pure-Rust incremental-LSTM rollout search (+ 18-card exact leaf solver) on close mid-game
///    and tribute-return decisions.
/// 3. The playing strategy (guandan_core::strategy): do not feed an opponent and do not steal
///    the partner's lead.
pub fn choose(net: &Net, g: &Game, deep: bool) -> Move {
    choose_with_info(net, g, deep).0
}

/// The move the AI plays and the reason why.
pub fn choose_with_info(net: &Net, g: &Game, deep: bool) -> (Move, AgentInfo) {
    let (moves, q, z) = scores(net, g);
    if moves.is_empty() {
        return (
            Move::pass(),
            AgentInfo { source: R_NET, reason: Reason::new(R_FORCED), veto: None, alts: Vec::new() },
        );
    }
    let best = (0..q.len()).max_by(|&a, &b| q[a].partial_cmp(&q[b]).unwrap_or(std::cmp::Ordering::Equal)).unwrap();
    let cfg = endgame_cfg(deep);
    let logits = net.belief_logits(&z);
    let mut chosen = best;
    let mut source = R_NET;
    if moves.len() > 1 {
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
                early_close_gap: if deep { 0.09 } else { 0.08 },
                // v1.16.1: the same sampled worlds as the Python presets (32 / 40 / 48)
                worlds: if cl > 56 { 32 } else { 40 },
                top_k: if cl > 56 { 3 } else { 4 },
                close_gap: if deep { 0.12 } else { 0.10 },
                max_cand_gap: 0.45,
                prior: 0.35,
                margin_se: if cl > 56 { 0.85 } else { 0.75 },
                floor: cfg.floor,
                bomb_gamma: 0.25,
                solver_leaf_cards: 20,
                early_oracle_plies: 12,
                early_oracle_blend: 1.0,
                search_return: true,
                return_gap: if deep { 0.25 } else { 0.20 },
                return_top_k: 4,
                smc_oversample: 2,
                smc_last_k: 6,
                threads: cfg.threads,
                ..RolloutCfg::default()
            };
            if let Some(i) = net.fast.rollout_choose(g, best, &q_levels, logits.as_deref(), &ro_cfg, rand::random::<u64>()) {
                chosen = i;
                source = R_SEARCH;
            }
        }
    }
    // the playing strategy on top of the network / the search
    let strat = StrategyCfg::default();
    let mut rng = Rng::new(rand::random::<u64>());
    let res = strategy::apply_strategy(g, g.current, &moves, &q, chosen, logits.as_deref(), &strat, &mut rng);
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
    order.sort_by(|&a, &b| q[b].partial_cmp(&q[a]).unwrap_or(std::cmp::Ordering::Equal));
    let mut alts = Vec::new();
    for i in order.into_iter().take(6) {
        if i == picked {
            continue;
        }
        let alt_veto = match res.verdicts.get(i) {
            Some(Verdict::Veto(r)) => Some(r.clone()),
            _ => None,
        };
        alts.push((moves[i].clone(), q[i] * 3.0, alt_veto));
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
