use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList};

use crate::cards::*;
use crate::features::*;
use crate::game::*;
use crate::moves::*;
use crate::search::Rollouts;
use crate::strategy::{self, StrategyCfg, Verdict};
use crate::venv::VecEnv;

type PyMove = (u8, u8, Vec<u8>);

fn to_py(m: &Move) -> PyMove {
    (m.kind as u8, m.key, m.cards.clone())
}

fn from_py(kind: u8, key: u8, cards: Vec<u8>) -> PyResult<Move> {
    let k = Kind::from_u8(kind).ok_or_else(|| PyValueError::new_err("bad kind"))?;
    if cards.iter().any(|&c| c >= 54) {
        return Err(PyValueError::new_err("bad card"));
    }
    Ok(Move::new(k, key, cards))
}

fn f32_bytes(v: &[f32]) -> Vec<u8> {
    let mut out = Vec::with_capacity(v.len() * 4);
    for x in v {
        out.extend_from_slice(&x.to_le_bytes());
    }
    out
}

#[pyclass(name = "VecEnv", module = "guandan._core")]
pub struct PyVecEnv {
    inner: VecEnv,
}

#[pymethods]
impl PyVecEnv {
    #[new]
    #[pyo3(signature = (n, seed, random_levels = true, a_fail_limit = 3, tribute = true))]
    fn new(n: usize, seed: u64, random_levels: bool, a_fail_limit: u8, tribute: bool) -> Self {
        PyVecEnv { inner: VecEnv::new(n, seed, random_levels, Rules { a_fail_limit, tribute }) }
    }

    fn __len__(&self) -> usize {
        self.inner.len()
    }

    /// Returns (players, states, hists, actions, offsets); arrays are raw uint8 bytes.
    fn observe<'py>(
        &mut self,
        py: Python<'py>,
    ) -> (Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Vec<u32>) {
        let (p, s, h, a, o) = self.inner.observe();
        (PyBytes::new(py, &p), PyBytes::new(py, &s), PyBytes::new(py, &h), PyBytes::new(py, &a), o)
    }

    #[pyo3(signature = (choices, record = true))]
    fn step(&mut self, choices: Vec<u32>, record: bool) -> PyResult<Vec<(usize, u8, u8, bool)>> {
        if choices.len() != self.inner.len() {
            return Err(PyValueError::new_err("choices length mismatch"));
        }
        Ok(self
            .inner
            .step(&choices, record)
            .into_iter()
            .map(|r| (r.env, r.win_team, r.gain, r.match_over))
            .collect())
    }

    /// Like `step` with recording; `q[i]` is the network's value (in levels) of the chosen
    /// move. Used for TD(lambda) targets, see `set_td_lambda`.
    fn step_q(&mut self, choices: Vec<u32>, q: Vec<f32>) -> PyResult<Vec<(usize, u8, u8, bool)>> {
        if choices.len() != self.inner.len() || q.len() != self.inner.len() {
            return Err(PyValueError::new_err("choices / q length mismatch"));
        }
        Ok(self
            .inner
            .step_q(&choices, Some(&q), true)
            .into_iter()
            .map(|r| (r.env, r.win_team, r.gain, r.match_over))
            .collect())
    }

    /// 1.0 (default): training targets are round outcomes. Below 1: lambda-returns that mix
    /// the outcome with the values passed to `step_q` at the same player's later decisions.
    fn set_td_lambda(&mut self, lambda: f32) {
        self.inner.set_td_lambda(lambda);
    }

    fn rule_choices(&mut self) -> Vec<u32> {
        self.inner.rule_choices()
    }

    fn num_samples(&self) -> usize {
        self.inner.num_samples()
    }

    /// Returns (n, states, hists, actions, targets_f32_le).
    fn take_samples<'py>(
        &mut self,
        py: Python<'py>,
    ) -> (usize, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>) {
        let (n, s, h, a, t) = self.inner.take_samples();
        (n, PyBytes::new(py, &s), PyBytes::new(py, &h), PyBytes::new(py, &a), PyBytes::new(py, &f32_bytes(&t)))
    }

    /// Record the other players' hands with every sample (auxiliary labels, see take_hidden).
    fn set_record_hidden(&mut self, on: bool) {
        self.inner.set_record_hidden(on);
    }

    /// Hidden-hand labels (324 bits per sample) of the samples returned by the last take_samples.
    fn take_hidden<'py>(&mut self, py: Python<'py>) -> Bound<'py, PyBytes> {
        PyBytes::new(py, &self.inner.take_hidden())
    }

    /// Round outcomes (levels, from each sample's team) of the samples of the last take_samples.
    fn take_returns<'py>(&mut self, py: Python<'py>) -> Bound<'py, PyBytes> {
        PyBytes::new(py, &f32_bytes(&self.inner.take_returns()))
    }

    /// Hands of the other three players seen from the player to move in every environment
    /// (324 bits each, as in the hidden-hand labels).
    fn observe_hidden<'py>(&self, py: Python<'py>) -> Bound<'py, PyBytes> {
        PyBytes::new(py, &self.inner.observe_hidden())
    }

    /// Only the given seats of environment `i` produce training samples from now on.
    fn set_learners(&mut self, i: usize, seats: [bool; 4]) {
        self.inner.set_learners(i, seats);
    }

    /// Seat to move in every environment.
    fn current_players(&self) -> Vec<u8> {
        self.inner.current_players()
    }

    /// A copy of the game running in environment `i`.
    fn game(&self, i: usize) -> PyGame {
        PyGame { g: self.inner.games[i].clone() }
    }

    fn levels(&self, i: usize) -> (u8, [u8; 2], i8) {
        let g = &self.inner.games[i];
        (g.level, g.team_level, g.banker)
    }
}

#[pyclass(name = "Game", module = "guandan._core")]
#[derive(Clone)]
pub struct PyGame {
    g: Game,
}

#[pymethods]
impl PyGame {
    #[new]
    #[pyo3(signature = (seed, a_fail_limit = 3, tribute = true))]
    fn new(seed: u64, a_fail_limit: u8, tribute: bool) -> Self {
        PyGame { g: Game::new(seed, Rules { a_fail_limit, tribute }) }
    }

    fn copy(&self) -> Self {
        self.clone()
    }

    /// Reset this game to the start of a round as seen by one player, for playing against an
    /// external referee (packaging/arena): `hands` are the four hands at that moment (the
    /// player's own real hand, placeholders of the right size for the others), `tribute` the
    /// tribute / return records (from, to, card, is_return), `phase` 0 = return, 1 = play.
    /// `prev_order` is the finishing order of the previous round — what the tribute of this
    /// round was computed from (a round put back from a record needs it, so that the tribute
    /// can be done again when the hands are swapped).
    #[pyo3(signature = (team_level, banker, level, hands, current, tribute = vec![], anti_tribute = false,
                        a_fail = [0, 0], phase = 1, pending_returns = vec![], lead_after_tribute = 0,
                        prev_order = None))]
    #[allow(clippy::too_many_arguments)]
    fn set_view(
        &mut self,
        team_level: [u8; 2],
        banker: i8,
        level: u8,
        hands: Vec<Vec<u8>>,
        current: u8,
        tribute: Vec<(u8, u8, u8, bool)>,
        anti_tribute: bool,
        a_fail: [u8; 2],
        phase: u8,
        pending_returns: Vec<(u8, u8)>,
        lead_after_tribute: u8,
        prev_order: Option<Vec<u8>>,
    ) -> PyResult<()> {
        if hands.len() != 4 || level > 12 || current > 3 || team_level.iter().any(|&l| l > 12) {
            return Err(PyValueError::new_err("bad view"));
        }
        let mut hs = [[0u8; 54]; 4];
        for (p, h) in hands.iter().enumerate() {
            for &c in h {
                if c >= 54 || hs[p][c as usize] >= 2 {
                    return Err(PyValueError::new_err("bad card in hand"));
                }
                hs[p][c as usize] += 1;
            }
        }
        let g = &mut self.g;
        g.team_level = team_level;
        g.banker = banker;
        g.level = level;
        g.a_fail = a_fail;
        g.hands = hs;
        g.dealt = hs;
        g.played = [[0; 54]; 4];
        g.current = current;
        g.phase = if phase == 0 { Phase::Return } else { Phase::Play };
        g.last_move = None;
        g.last_player = current;
        g.passes = 0;
        g.finished.clear();
        g.history.clear();
        g.tribute = tribute.into_iter().map(|(from, to, card, is_return)| TributeRec { from, to, card, is_return }).collect();
        g.anti_tribute = anti_tribute;
        g.pending_returns = pending_returns;
        g.lead_after_tribute = lead_after_tribute;
        g.jiefeng = false;
        g.trick_id = 0;
        g.bombs = [0; 4];
        g.winner = -1;
        // the finishing order of the previous round (the tribute of this round comes from it)
        g.prev_order = match prev_order {
            Some(o) if o.len() == 4 => Some([o[0], o[1], o[2], o[3]]),
            _ => None,
        };
        Ok(())
    }

    /// Make the hidden hand of player `p` contain `cards` by swapping cards with the other
    /// hidden hands (never with `me`); hand sizes stay the same. For replaying the moves of
    /// players whose hands are unknown (see set_view).
    fn ensure_holds(&mut self, p: u8, me: u8, cards: Vec<u8>) -> PyResult<()> {
        if p > 3 || me > 3 || p == me {
            return Err(PyValueError::new_err("bad player"));
        }
        let need = hand_from_cards(&cards);
        let hs = &mut self.g.hands;
        for t in 0..54usize {
            while hs[p as usize][t] < need[t] {
                let q = (0..4u8)
                    .find(|&q| q != p && q != me && hs[q as usize][t] > 0)
                    .ok_or_else(|| PyValueError::new_err("card not available in hidden hands"))?;
                // give q one of p's cards that p does not need
                let spare = (0..54usize)
                    .find(|&s| s != t && hs[p as usize][s] > need[s] && hs[q as usize][s] < 2)
                    .ok_or_else(|| PyValueError::new_err("no spare card to swap"))?;
                hs[q as usize][t] -= 1;
                hs[p as usize][t] += 1;
                hs[p as usize][spare] -= 1;
                hs[q as usize][spare] += 1;
            }
        }
        Ok(())
    }

    /// Exact level change for the team of the player to move after each of `moves`, assuming
    /// every hand is visible (call it on a determinized copy) and perfect play to the end of the
    /// round. None for every move when the search exceeds `max_nodes`.
    #[pyo3(signature = (moves, max_nodes = 2_000_000))]
    fn solve_moves(&self, py: Python<'_>, moves: Vec<PyMove>, max_nodes: u64) -> PyResult<Vec<Option<f32>>> {
        if self.g.phase != Phase::Play {
            return Err(PyValueError::new_err("solve_moves needs the play phase"));
        }
        let mv: Vec<Move> = moves.into_iter().map(|(k, key, c)| from_py(k, key, c)).collect::<PyResult<_>>()?;
        let g = self.g.clone();
        Ok(py.allow_threads(move || crate::endgame::solve_moves(&g, &mv, max_nodes)))
    }

    /// Endgame search for the player to move (see endgame::endgame_choose_ext): index into
    /// legal_moves() of a better move than `net_choice`, or None to keep the network's move.
    /// `belief_logits` = 324 belief logits (preferred); `expect` = 162 expected copies fallback;
    /// `q_levels` = network Q values in level units for all legal moves.
    #[pyo3(signature = (net_choice, expect = None, cards = 20, worlds = 16, floor = 0.02, max_nodes = 400_000, margin = 0.0, threads = 4, seed = 0, belief_logits = None, q_levels = None, prior = 0.0, max_cands = 0, q_gap = 0.0, bomb_gamma = 0.0, max_seconds = 0.0))]
    #[allow(clippy::too_many_arguments)]
    fn endgame_choose(
        &self,
        py: Python<'_>,
        net_choice: usize,
        expect: Option<Vec<f32>>,
        cards: u32,
        worlds: usize,
        floor: f32,
        max_nodes: u64,
        margin: f32,
        threads: usize,
        seed: u64,
        belief_logits: Option<Vec<f32>>,
        q_levels: Option<Vec<f32>>,
        prior: f32,
        max_cands: usize,
        q_gap: f32,
        bomb_gamma: f32,
        max_seconds: f64,
    ) -> PyResult<Option<usize>> {
        let e = match expect {
            Some(v) if v.len() == 162 => {
                let mut e = [[0f32; 54]; 3];
                for r in 0..3 {
                    e[r].copy_from_slice(&v[r * 54..(r + 1) * 54]);
                }
                Some(e)
            }
            Some(_) => return Err(PyValueError::new_err("expect must have 162 values")),
            None => None,
        };
        if let Some(ref lg) = belief_logits {
            if lg.len() != HIDDEN_DIM {
                return Err(PyValueError::new_err("belief_logits must have 324 values"));
            }
        }
        let cfg = crate::endgame::EndgameCfg { cards, worlds, floor, max_nodes, margin, prior, max_cands, q_gap, max_seconds, threads };
        let g = self.g.clone();
        Ok(py.allow_threads(move || {
            crate::endgame::endgame_choose_full(
                &g,
                net_choice,
                &cfg,
                e.as_ref(),
                belief_logits.as_deref(),
                q_levels.as_deref(),
                bomb_gamma,
                None,
                seed,
            )
        }))
    }

    /// The other three hands seen from player `me` (default: the player to move), 324 bits:
    /// the extra input of a perfect-information (oracle) network.
    #[pyo3(signature = (me = None))]
    fn encode_hidden<'py>(&self, py: Python<'py>, me: Option<u8>) -> Bound<'py, PyBytes> {
        let mut x = vec![0u8; HIDDEN_DIM];
        encode_hidden(&self.g, me.unwrap_or(self.g.current), &mut x);
        PyBytes::new(py, &x)
    }

    /// Cards still held by all four players.
    fn cards_left(&self) -> u32 {
        self.g.hands.iter().map(hand_count).sum()
    }

    /// Copy with the hidden hands re-sampled from the point of view of `me` (default: current player).
    #[pyo3(signature = (seed, me = None))]
    fn determinize(&self, seed: u64, me: Option<u8>) -> Self {
        let mut rng = Rng::new(seed);
        let me = me.unwrap_or(self.g.current);
        PyGame { g: self.g.determinize(me, &mut rng) }
    }

    /// Like determinize, guided by `expect`: 3 x 54 expected copies of every card type in the
    /// hands of the players 1, 2 and 3 seats after `me` (flattened). See Game::determinize_weighted.
    #[pyo3(signature = (seed, expect, floor = 0.05, me = None))]
    fn determinize_weighted(&self, seed: u64, expect: Vec<f32>, floor: f32, me: Option<u8>) -> PyResult<Self> {
        if expect.len() != 3 * 54 {
            return Err(PyValueError::new_err("expect must have 162 values"));
        }
        let mut e = [[0f32; 54]; 3];
        for r in 0..3 {
            for t in 0..54 {
                e[r][t] = expect[r * 54 + t];
            }
        }
        let mut rng = Rng::new(seed);
        let me = me.unwrap_or(self.g.current);
        Ok(PyGame { g: self.g.determinize_weighted(me, &e, floor, &mut rng) })
    }

    /// Sample hidden hands from the network's 324 belief logits (see Game::determinize_belief).
    #[pyo3(signature = (seed, logits, floor = 0.02, me = None, bomb_gamma = 0.0))]
    fn determinize_belief(&self, seed: u64, logits: Vec<f32>, floor: f32, me: Option<u8>, bomb_gamma: f32) -> PyResult<Self> {
        if logits.len() != HIDDEN_DIM {
            return Err(PyValueError::new_err("logits must have 324 values"));
        }
        let mut rng = Rng::new(seed);
        let me = me.unwrap_or(self.g.current);
        Ok(PyGame { g: self.g.determinize_belief_clustered(me, &logits, floor, bomb_gamma, &mut rng) })
    }

    fn round_reward(&self, team: u8) -> f32 {
        self.g.round_reward(team)
    }

    /// Bombs played this round: [4-5 cards, 6+ cards, straight flush, joker bomb].
    #[getter]
    fn bombs(&self) -> [u8; 4] {
        self.g.bombs
    }

    fn multiplier(&self, doubles: [bool; 4], cap: u32) -> u32 {
        ScoreRules { doubles, cap }.multiplier(&self.g.bombs)
    }

    fn round_score(&self, team: u8, doubles: [bool; 4], cap: u32) -> f32 {
        self.g.round_score(team, &ScoreRules { doubles, cap })
    }

    #[getter]
    fn phase(&self) -> u8 {
        self.g.phase as u8
    }
    #[getter]
    fn current(&self) -> u8 {
        self.g.current
    }
    #[getter]
    fn level(&self) -> u8 {
        self.g.level
    }
    #[getter]
    fn team_level(&self) -> [u8; 2] {
        self.g.team_level
    }
    #[getter]
    fn banker(&self) -> i8 {
        self.g.banker
    }
    #[getter]
    fn round_no(&self) -> u32 {
        self.g.round_no
    }
    #[getter]
    fn a_fail(&self) -> [u8; 2] {
        self.g.a_fail
    }
    #[getter]
    fn finished(&self) -> Vec<u8> {
        self.g.finished.clone()
    }
    #[getter]
    fn last_player(&self) -> u8 {
        self.g.last_player
    }
    #[getter]
    fn passes(&self) -> u8 {
        self.g.passes
    }
    #[getter]
    fn jiefeng(&self) -> bool {
        self.g.jiefeng
    }
    #[getter]
    fn winner(&self) -> i8 {
        self.g.winner
    }
    #[getter]
    fn anti_tribute(&self) -> bool {
        self.g.anti_tribute
    }
    #[getter]
    fn trick_id(&self) -> u32 {
        self.g.trick_id
    }
    #[getter]
    fn is_leading(&self) -> bool {
        self.g.is_leading()
    }
    #[getter]
    fn wild(&self) -> u8 {
        wild_type(self.g.level)
    }

    fn hand(&self, p: usize) -> Vec<u8> {
        hand_to_vec(&self.g.hands[p & 3])
    }
    fn dealt(&self, p: usize) -> Vec<u8> {
        hand_to_vec(&self.g.dealt[p & 3])
    }
    /// The four hands as they were dealt, before the tribute moved any card: the cards
    /// that were given are taken back, so the deal itself is left.
    fn dealt_before_tribute(&self) -> Vec<Vec<u8>> {
        let hs = self.g.dealt_before_tribute();
        (0..4).map(|p| hand_to_vec(&hs[p])).collect()
    }
    /// Play the round again with the hands swapped: `perm[p]` is the seat whose hand seat
    /// `p` gets. The tribute of the round is done again with the new hands, so the play
    /// goes on from the tribute.
    fn replay_swapped(&mut self, perm: Vec<u8>, leader: u8) -> PyResult<()> {
        if perm.len() != 4 || leader > 3 {
            return Err(PyValueError::new_err("bad permutation"));
        }
        let mut p = [0u8; 4];
        let mut seen = [false; 4];
        for i in 0..4 {
            let v = perm[i];
            if v > 3 || seen[v as usize] {
                return Err(PyValueError::new_err("bad permutation"));
            }
            seen[v as usize] = true;
            p[i] = v;
        }
        self.g.replay_swapped(p, leader);
        Ok(())
    }
    fn played(&self, p: usize) -> Vec<u8> {
        hand_to_vec(&self.g.played[p & 3])
    }
    fn hand_counts(&self) -> [u32; 4] {
        [0, 1, 2, 3].map(|p| hand_count(&self.g.hands[p]))
    }
    fn last_move(&self) -> Option<PyMove> {
        self.g.last_move.as_ref().map(to_py)
    }
    fn history(&self) -> Vec<(u8, u8, u8, Vec<u8>)> {
        self.g.history.iter().map(|(p, m)| (*p, m.kind as u8, m.key, m.cards.clone())).collect()
    }
    fn tribute(&self) -> Vec<(u8, u8, u8, bool)> {
        self.g.tribute.iter().map(|t| (t.from, t.to, t.card, t.is_return)).collect()
    }
    fn pending_returns(&self) -> Vec<(u8, u8)> {
        self.g.pending_returns.clone()
    }
    /// (order, win_team, gain, match_over, levels_before, levels_after, a_reset)
    fn last_result(&self) -> Option<([u8; 4], u8, u8, bool, [u8; 2], [u8; 2], bool)> {
        self.g
            .last_result
            .as_ref()
            .map(|r| (r.order, r.win_team, r.gain, r.match_over, r.levels_before, r.levels_after, r.a_reset))
    }
    fn legal_moves(&self) -> Vec<PyMove> {
        self.g.legal_moves().iter().map(to_py).collect()
    }
    fn legal_interpretations(&self, cards: Vec<u8>) -> Vec<PyMove> {
        self.g.legal_interpretations(&cards).iter().map(to_py).collect()
    }
    fn apply(&mut self, kind: u8, key: u8, cards: Vec<u8>) -> PyResult<()> {
        let m = from_py(kind, key, cards)?;
        self.g.apply(&m).map_err(PyValueError::new_err)
    }
    fn next_round(&mut self) {
        self.g.next_round();
    }
    fn new_match(&mut self) {
        self.g.new_match();
    }
    #[pyo3(signature = (team_level, banker, redeal = true))]
    fn set_levels(&mut self, team_level: [u8; 2], banker: i8, redeal: bool) {
        self.g.set_levels([team_level[0].min(12), team_level[1].min(12)], banker);
        if redeal {
            self.g.round_no = 0;
            self.g.prev_order = None;
            self.g.start_round();
        }
    }
    /// Deal the four hands again at the same level (the same banker and the same tribute).
    fn redeal(&mut self) {
        self.g.redeal();
    }
    fn rule_choice(&self) -> usize {
        let mv = self.g.legal_moves();
        crate::bot::rule_choose(&self.g, &mv)
    }
    /// Features for the current player: (state, hist, actions, n_moves); actions follow legal_moves() order.
    /// Hand part of the OracleHead input for `me` (default: the player to move), all four
    /// hands visible: ORACLE_HAND values with `sf` (v1.16 heads), ORACLE_HAND_V1 without.
    #[pyo3(signature = (sf = true, me = None))]
    fn oracle_hand_feats(&self, sf: bool, me: Option<u8>) -> Vec<f32> {
        let n = if sf { crate::fastnet::ORACLE_HAND } else { crate::fastnet::ORACLE_HAND_V1 };
        let mut out = vec![0f32; n];
        crate::fastnet::oracle_hand_feats(&self.g, me.unwrap_or(self.g.current), sf, &mut out);
        out
    }

    fn encode<'py>(&self, py: Python<'py>) -> (Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, usize) {
        let me = self.g.current;
        let mv = self.g.legal_moves();
        let mut s = vec![0u8; STATE_DIM];
        let mut h = vec![0u8; HIST_LEN * HIST_DIM];
        encode_state(&self.g, me, &mut s);
        encode_history(&self.g, me, &mut h);
        let mut a = vec![0u8; mv.len() * ACTION_DIM];
        for (k, m) in mv.iter().enumerate() {
            encode_action(&self.g, me, m, &mut a[k * ACTION_DIM..(k + 1) * ACTION_DIM]);
        }
        (PyBytes::new(py, &s), PyBytes::new(py, &h), PyBytes::new(py, &a), mv.len())
    }
    /// Replay this round's plays and encode the last `last` decisions of the other players:
    /// (players, states, hists, actions, offsets, chosen); chosen = 2**32-1 when the move
    /// actually played was not available to that player's hand in this world.
    #[allow(clippy::type_complexity)]
    #[pyo3(signature = (me, last = 16))]
    fn replay_decisions<'py>(
        &self,
        py: Python<'py>,
        me: u8,
        last: usize,
    ) -> (Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Vec<u32>, Vec<u32>) {
        let r = self.g.replay_decisions(me, last);
        (
            PyBytes::new(py, &r.players),
            PyBytes::new(py, &r.states),
            PyBytes::new(py, &r.hists),
            PyBytes::new(py, &r.actions),
            r.offsets,
            r.chosen,
        )
    }
    fn describe(&self, kind: u8, key: u8, cards: Vec<u8>) -> PyResult<String> {
        Ok(from_py(kind, key, cards)?.describe(self.g.level))
    }
}

#[pyclass(name = "Rollouts", module = "guandan._core")]
pub struct PyRollouts {
    inner: Rollouts,
}

#[pymethods]
impl PyRollouts {
    #[new]
    fn new(games: Vec<PyRef<PyGame>>) -> Self {
        PyRollouts { inner: Rollouts::new(games.iter().map(|g| g.g.clone()).collect()) }
    }

    /// (indices, players, states, hists, actions, offsets) of unfinished games.
    fn observe<'py>(
        &mut self,
        py: Python<'py>,
    ) -> (Vec<u32>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Vec<u32>) {
        let (i, p, s, h, a, o) = self.inner.observe();
        (i, PyBytes::new(py, &p), PyBytes::new(py, &s), PyBytes::new(py, &h), PyBytes::new(py, &a), o)
    }

    fn step(&mut self, choices: Vec<u32>) {
        self.inner.step(&choices);
    }

    /// Rule-bot choices for the games of the last `observe`.
    fn rule_choices(&self) -> Vec<u32> {
        self.inner.rule_choices()
    }

    /// A copy of game `i`.
    fn game(&self, i: usize) -> PyGame {
        PyGame { g: self.inner.games[i].clone() }
    }

    fn __len__(&self) -> usize {
        self.inner.games.len()
    }

    fn rewards(&self, team: u8) -> Vec<f32> {
        self.inner.rewards(team)
    }

    /// Scores under a multiplier system: doubles = [4-5 bomb, 6+ bomb, straight flush, joker bomb].
    fn scores(&self, team: u8, doubles: [bool; 4], cap: u32) -> Vec<f32> {
        self.inner.scores(team, &ScoreRules { doubles, cap })
    }

    fn multipliers(&self, doubles: [bool; 4], cap: u32) -> Vec<u32> {
        self.inner.multipliers(&ScoreRules { doubles, cap })
    }

    fn done(&self) -> Vec<bool> {
        self.inner.done.clone()
    }
}

#[pyfunction]
fn dims() -> (usize, usize, usize, usize) {
    (STATE_DIM, HIST_LEN, HIST_DIM, ACTION_DIM)
}

#[pyfunction]
fn hidden_dim() -> usize {
    HIDDEN_DIM
}

/// Feature sizes of models before v1.16 (no straight-flush features) and of the OracleHead
/// hand part: (STATE_DIM_V1, ACTION_DIM_V1, SF_DIM, ORACLE_HAND_V1, ORACLE_HAND).
#[pyfunction]
fn dims_v1() -> (usize, usize, usize, usize, usize) {
    (STATE_DIM_V1, ACTION_DIM_V1, SF_DIM, crate::fastnet::ORACLE_HAND_V1, crate::fastnet::ORACLE_HAND)
}

#[pyfunction]
fn classify_cards(cards: Vec<u8>, level: u8) -> Vec<PyMove> {
    classify(&cards, level).iter().map(to_py).collect()
}

#[pyfunction]
fn card_label(t: u8) -> String {
    card_name(t)
}

#[pyfunction]
fn kind_name(k: u8) -> String {
    Kind::from_u8(k).map(|k| k.name().to_string()).unwrap_or_default()
}

/// The playing-strategy rules on top of the network's (or the search's) choice.
///
/// `moves` is a list of (kind, key, cards) and `values` the network's value of each of them
/// (same order). `preferred` is the index the network / the search would play. `belief` are
/// the network's belief logits about the hidden hands (or None, then the "the opponent cannot
/// beat this type" exception cannot be judged).
///
/// Returns `{"chosen": index, "verdicts": [{"code", "seat", "count", "kind", "percent",
/// "veto"} ...]}`: the move to play and what the strategy thought of every candidate.
#[pyfunction]
#[pyo3(signature = (game, me, moves, values, preferred, belief = None, seed = 0,
                    avoid_feed = true, partner_rule = true, worlds = 6, beat_frac_max = 0.25))]
#[allow(clippy::too_many_arguments)]
fn apply_strategy<'py>(
    py: Python<'py>,
    game: &PyGame,
    me: u8,
    moves: Vec<PyMove>,
    values: Vec<f32>,
    preferred: usize,
    belief: Option<Vec<f32>>,
    seed: u64,
    avoid_feed: bool,
    partner_rule: bool,
    worlds: usize,
    beat_frac_max: f32,
) -> PyResult<Bound<'py, PyDict>> {
    if moves.len() != values.len() {
        return Err(PyValueError::new_err("moves and values must have the same length"));
    }
    let mut mvs = Vec::with_capacity(moves.len());
    for (kind, key, cards) in moves {
        mvs.push(from_py(kind, key, cards)?);
    }
    let cfg = StrategyCfg { avoid_feed, partner_rule, worlds, beat_frac_max, ..StrategyCfg::default() };
    let mut rng = Rng::new(seed);
    let res = strategy::apply_strategy(&game.g, me, &mvs, &values, preferred, belief.as_deref(), &cfg, &mut rng);
    let out = PyDict::new(py);
    out.set_item("chosen", res.chosen)?;
    let mut verdicts: Vec<Bound<'py, PyDict>> = Vec::with_capacity(res.verdicts.len());
    for v in res.verdicts.iter() {
        let d = PyDict::new(py);
        let (code, seat, count, kind, percent, veto) = match v {
            Verdict::Ok => ("ok", None, None, None, None, false),
            Verdict::Allowed(r) => (r.code, r.seat, r.count, r.kind, r.percent, false),
            Verdict::Veto(r) => (r.code, r.seat, r.count, r.kind, r.percent, true),
        };
        d.set_item("code", code)?;
        d.set_item("seat", seat)?;
        d.set_item("count", count)?;
        d.set_item("kind", kind)?;
        d.set_item("percent", percent)?;
        d.set_item("veto", veto)?;
        verdicts.push(d);
    }
    out.set_item("verdicts", PyList::new(py, verdicts)?)?;
    Ok(out)
}

#[pyclass(name = "FastNet", module = "guandan._core")]
#[derive(Clone)]
pub struct PyFastNet {
    inner: std::sync::Arc<crate::fastnet::FastNet>,
}

#[pymethods]
impl PyFastNet {
    #[new]
    #[pyo3(signature = (l, hist_len, w_ih, w_hh, b_lstm, state_mlp, head, belief = None))]
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    fn new(
        l: usize,
        hist_len: usize,
        w_ih: Vec<f32>,
        w_hh: Vec<f32>,
        b_lstm: Vec<f32>,
        state_mlp: Vec<(Vec<f32>, Vec<f32>, usize, usize)>,
        head: Vec<(Vec<f32>, Vec<f32>, usize, usize)>,
        belief: Option<(Vec<f32>, Vec<f32>, usize, usize)>,
    ) -> PyResult<Self> {
        let net = crate::fastnet::FastNet::new(l, hist_len, w_ih, w_hh, b_lstm, state_mlp, head, belief)
            .map_err(PyValueError::new_err)?;
        Ok(PyFastNet { inner: std::sync::Arc::new(net) })
    }

    #[pyo3(signature = (game, want_belief = false))]
    fn evaluate_game(&self, py: Python<'_>, game: &PyGame, want_belief: bool) -> (Vec<PyMove>, Vec<f32>, Option<Vec<f32>>) {
        let g = game.g.clone();
        let net = self.inner.clone();
        let (mvs, q, lg) = py.allow_threads(move || net.evaluate_game(&g, want_belief));
        (mvs.iter().map(to_py).collect(), q, lg)
    }

    fn has_oracle(&self) -> bool {
        self.inner.has_oracle()
    }

    #[pyo3(signature = (fc0, ln0, fc1, ln1, fc2))]
    #[allow(clippy::type_complexity)]
    fn set_oracle(
        &mut self,
        fc0: (Vec<f32>, Vec<f32>, usize, usize),
        ln0: (Vec<f32>, Vec<f32>),
        fc1: (Vec<f32>, Vec<f32>, usize, usize),
        ln1: (Vec<f32>, Vec<f32>),
        fc2: (Vec<f32>, Vec<f32>, usize, usize),
    ) -> PyResult<()> {
        let mut cloned = (*self.inner).clone();
        cloned.set_oracle(fc0, ln0, fc1, ln1, fc2).map_err(PyValueError::new_err)?;
        self.inner = std::sync::Arc::new(cloned);
        Ok(())
    }

    fn eval_oracle_game(&self, game: &PyGame, move_idx: usize) -> f32 {
        self.inner.eval_oracle_standalone(&game.g, move_idx)
    }

    /// Training data for the OracleHead from `rounds` self-play rounds (seeds `seed..`), see
    /// FastNet::oracle_selfplay. Returns (n, hand f32 [n, H], z f32 [n, z_dim], action u8
    /// [n, ACTION_DIM], q_lvl f32 [n], target f32 [n]) as bytes.
    #[pyo3(signature = (rounds, seed, eps = 0.02, sf = true, threads = 8))]
    #[allow(clippy::type_complexity)]
    fn oracle_selfplay<'py>(
        &self,
        py: Python<'py>,
        rounds: usize,
        seed: u64,
        eps: f32,
        sf: bool,
        threads: usize,
    ) -> (usize, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>) {
        let net = self.inner.clone();
        let parts = py.allow_threads(move || {
            let n_th = threads.max(1).min(rounds.max(1));
            std::thread::scope(|s| {
                let hs: Vec<_> = (0..n_th)
                    .map(|k| {
                        let net = &net;
                        s.spawn(move || {
                            let mut acc = (Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new());
                            let mut r = k;
                            while r < rounds {
                                let (h, z, a, q, y) = net.oracle_selfplay(seed + r as u64, eps, sf);
                                acc.0.extend(h);
                                acc.1.extend(z);
                                acc.2.extend(a);
                                acc.3.extend(q);
                                acc.4.extend(y);
                                r += n_th;
                            }
                            acc
                        })
                    })
                    .collect();
                hs.into_iter().map(|h| h.join().unwrap()).collect::<Vec<_>>()
            })
        });
        let (mut h, mut z, mut a, mut q, mut y) = (Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new());
        for p in parts {
            h.extend(p.0);
            z.extend(p.1);
            a.extend(p.2);
            q.extend(p.3);
            y.extend(p.4);
        }
        let n = q.len();
        (n, PyBytes::new(py, &f32_bytes(&h)), PyBytes::new(py, &f32_bytes(&z)), PyBytes::new(py, &a),
         PyBytes::new(py, &f32_bytes(&q)), PyBytes::new(py, &f32_bytes(&y)))
    }

    #[pyo3(signature = (game, net_choice, q_levels, belief_logits = None, min_cards = 27, max_cards = 56, worlds = 16, top_k = 3, close_gap = 0.08, max_cand_gap = 0.45, prior = 0.35, margin_se = 0.75, floor = 0.02, bomb_gamma = 0.0, solver_leaf_cards = 0, search_return = true, return_gap = 0.20, return_top_k = 4, smc_oversample = 1, smc_last_k = 6, threads = 8, seed = 0, early_cards = 56, early_close_gap = 0.06, oracle_plies = 0, oracle_blend = 0.0, early_oracle_plies = 0, early_oracle_blend = 0.0, margin_abs = 0.0, early_margin_abs = 0.0, max_seconds = 0.0))]
    #[allow(clippy::too_many_arguments)]
    fn rollout_choose(
        &self,
        py: Python<'_>,
        game: &PyGame,
        net_choice: usize,
        q_levels: Vec<f32>,
        belief_logits: Option<Vec<f32>>,
        min_cards: u32,
        max_cards: u32,
        worlds: usize,
        top_k: usize,
        close_gap: f32,
        max_cand_gap: f32,
        prior: f32,
        margin_se: f32,
        floor: f32,
        bomb_gamma: f32,
        solver_leaf_cards: u32,
        search_return: bool,
        return_gap: f32,
        return_top_k: usize,
        smc_oversample: usize,
        smc_last_k: usize,
        threads: usize,
        seed: u64,
        early_cards: u32,
        early_close_gap: f32,
        oracle_plies: u32,
        oracle_blend: f32,
        early_oracle_plies: u32,
        early_oracle_blend: f32,
        margin_abs: f32,
        early_margin_abs: f32,
        max_seconds: f64,
    ) -> PyResult<Option<usize>> {
        if let Some(ref lg) = belief_logits {
            if lg.len() != HIDDEN_DIM {
                return Err(PyValueError::new_err("belief_logits must have 324 values"));
            }
        }
        let cfg = crate::fastnet::RolloutCfg {
            min_cards,
            max_cards,
            early_cards,
            early_close_gap,
            worlds,
            top_k,
            close_gap,
            max_cand_gap,
            prior,
            margin_se,
            margin_abs,
            early_margin_abs,
            floor,
            bomb_gamma,
            solver_leaf_cards,
            oracle_plies,
            oracle_blend,
            early_oracle_plies,
            early_oracle_blend,
            search_return,
            return_gap,
            return_top_k,
            smc_oversample,
            smc_last_k,
            max_seconds,
            threads,
        };
        let g = game.g.clone();
        let net = self.inner.clone();
        Ok(py.allow_threads(move || net.rollout_choose(&g, net_choice, &q_levels, belief_logits.as_deref(), &cfg, seed)))
    }

    #[pyo3(signature = (game, net_choice, q_levels = None, belief_logits = None, cards = 26, worlds = 24, floor = 0.02, bomb_gamma = 0.0, max_nodes = 250_000, margin = 0.0, prior = 0.25, max_cands = 12, q_gap = 1.2, smc_oversample = 1, smc_last_k = 6, threads = 8, seed = 0, max_seconds = 0.0))]
    #[allow(clippy::too_many_arguments)]
    fn endgame_choose_smc(
        &self,
        py: Python<'_>,
        game: &PyGame,
        net_choice: usize,
        q_levels: Option<Vec<f32>>,
        belief_logits: Option<Vec<f32>>,
        cards: u32,
        worlds: usize,
        floor: f32,
        bomb_gamma: f32,
        max_nodes: u64,
        margin: f32,
        prior: f32,
        max_cands: usize,
        q_gap: f32,
        smc_oversample: usize,
        smc_last_k: usize,
        threads: usize,
        seed: u64,
        max_seconds: f64,
    ) -> PyResult<Option<usize>> {
        if let Some(ref lg) = belief_logits {
            if lg.len() != HIDDEN_DIM {
                return Err(PyValueError::new_err("belief_logits must have 324 values"));
            }
        }
        let cfg = crate::endgame::EndgameCfg { cards, worlds, floor, max_nodes, margin, prior, max_cands, q_gap, max_seconds, threads };
        let g = game.g.clone();
        let net = self.inner.clone();
        Ok(py.allow_threads(move || {
            let smc = if smc_oversample > 1 { Some((net.as_ref(), smc_oversample, smc_last_k)) } else { None };
            crate::endgame::endgame_choose_full(
                &g,
                net_choice,
                &cfg,
                None,
                belief_logits.as_deref(),
                q_levels.as_deref(),
                bomb_gamma,
                smc,
                seed,
            )
        }))
    }
}

/// The rule layer (理牌 + 出牌规则): the rule score of every candidate move.
///
/// `moves` is a list of (kind, key, cards). `weights` may set the points of the rule
/// layer ("hands", "dead", "bomb", "sf", "go_out", "small_lead", "small_follow",
/// "keep_bomb", "pass"); the defaults are `guandan_core::rules::RuleCfg::default()`.
/// `hard_margin` is how far the best move must be ahead of the second best before the
/// rules play it without asking the network (0 = never).
///
/// Returns `{"scores": [...], "chosen": index, "confidence": float, "hard": index or None,
/// "hands": int, "dead": int}`.
#[pyfunction]
#[pyo3(signature = (game, me, moves, weights = None, hard_margin = 0.0))]
fn rule_evaluate<'py>(
    py: Python<'py>,
    game: &PyGame,
    me: u8,
    moves: Vec<PyMove>,
    weights: Option<Bound<'py, PyDict>>,
    hard_margin: f32,
) -> PyResult<Bound<'py, PyDict>> {
    let mut mvs = Vec::with_capacity(moves.len());
    for (kind, key, cards) in moves {
        mvs.push(from_py(kind, key, cards)?);
    }
    let mut cfg = crate::rules::RuleCfg::default();
    if let Some(d) = weights {
        for (k, v) in d.iter() {
            let name: String = k.extract()?;
            let x: f32 = v.extract()?;
            match name.as_str() {
                "hands" => cfg.w_hands = x,
                "dead" => cfg.w_dead = x,
                "bomb" => cfg.w_bomb = x,
                "sf" => cfg.w_sf = x,
                "go_out" => cfg.w_go_out = x,
                "small_lead" => cfg.w_small_lead = x,
                "small_follow" => cfg.w_small_follow = x,
                "keep_bomb" => cfg.w_keep_bomb = x,
                "pass" => cfg.w_pass = x,
                _ => return Err(PyValueError::new_err(format!("unknown rule weight: {name}"))),
            }
        }
    }
    let v = crate::rules::evaluate(&game.g, me, &mvs, &cfg, hard_margin);
    let out = PyDict::new(py);
    out.set_item("scores", v.scores.clone())?;
    out.set_item("chosen", v.chosen)?;
    out.set_item("confidence", v.confidence)?;
    out.set_item("hard", v.hard)?;
    out.set_item("hands", v.hands)?;
    out.set_item("dead", v.dead)?;
    Ok(out)
}

/// The decomposition of a hand (理牌): the groups it can be played in and the leftovers.
#[pyfunction]
#[pyo3(signature = (hand, level))]
fn rule_decompose<'py>(py: Python<'py>, hand: Vec<u8>, level: u8) -> PyResult<Bound<'py, PyDict>> {
    let h = hand_from_cards(&hand);
    let d = crate::rules::decompose(&h, level);
    let out = PyDict::new(py);
    out.set_item("hands", d.hands)?;
    out.set_item("dead", d.dead)?;
    out.set_item("bombs", d.bombs)?;
    out.set_item("max_bomb", d.max_bomb)?;
    out.set_item("sfs", d.sfs)?;
    let mut groups: Vec<Bound<'py, PyDict>> = Vec::with_capacity(d.groups.len());
    for g in d.groups.iter() {
        let gd = PyDict::new(py);
        gd.set_item("kind", g.kind as u8)?;
        gd.set_item("key", g.key)?;
        gd.set_item("cards", g.cards.clone())?;
        groups.push(gd);
    }
    out.set_item("groups", PyList::new(py, groups)?)?;
    Ok(out)
}

/// The rule-based 还贡 (tribute return) choice (see treturn.rs).
///
/// The card a player gives back when the tribute is returned. The rule version returns the
/// smallest card that does not break a bomb / straight / tube / plate; the network's search
/// needs minutes for the same decision and, on the positions measured, rarely changes it.
///
/// Returns the move `(kind, key, cards)`, or `None` when the position is not a return
/// position or has no legal return.
#[pyfunction]
#[pyo3(signature = (game))]
fn rule_return_choice(game: &PyGame) -> Option<PyMove> {
    crate::treturn::return_choice(&game.g).map(|m| to_py(&m))
}

#[pymodule]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PyGame>()?;
    m.add_class::<PyVecEnv>()?;
    m.add_class::<PyRollouts>()?;
    m.add_class::<PyFastNet>()?;
    m.add_function(wrap_pyfunction!(dims, m)?)?;
    m.add_function(wrap_pyfunction!(hidden_dim, m)?)?;
    m.add_function(wrap_pyfunction!(dims_v1, m)?)?;
    m.add_function(wrap_pyfunction!(classify_cards, m)?)?;
    m.add_function(wrap_pyfunction!(card_label, m)?)?;
    m.add_function(wrap_pyfunction!(kind_name, m)?)?;
    m.add_function(wrap_pyfunction!(apply_strategy, m)?)?;
    m.add_function(wrap_pyfunction!(rule_evaluate, m)?)?;
    m.add_function(wrap_pyfunction!(rule_decompose, m)?)?;
    m.add_function(wrap_pyfunction!(rule_return_choice, m)?)?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
