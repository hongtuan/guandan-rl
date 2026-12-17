"""Policies on top of the Q-network: batched (for self-play / evaluation) and single-game
(for the battle server)."""
from __future__ import annotations

import os
import random
import re
import traceback
import warnings

import numpy as np

try:  # the portable build plays without PyTorch (see npnet.py)
    import torch
except ImportError:
    torch = None

from . import _core
from . import explain
warnings.filterwarnings("ignore", message="The given NumPy array is not writable")

STATE_DIM, HIST_LEN, HIST_DIM, ACTION_DIM = _core.dims()


def _no_grad(f):
    return torch.no_grad()(f) if torch is not None else f


def unpack_obs(obs):
    players, s, h, a, off = obs
    players = np.frombuffer(players, np.uint8)
    s = np.frombuffer(s, np.uint8).reshape(-1, STATE_DIM)
    h = np.frombuffer(h, np.uint8).reshape(-1, HIST_LEN, HIST_DIM)
    a = np.frombuffer(a, np.uint8).reshape(-1, ACTION_DIM)
    return players, s, h, a, np.asarray(off, np.int64)


def subset_obs(s, h, a, off, rows):
    """Select a subset of environments from a batched observation."""
    rows = np.asarray(rows, np.int64)
    n = off[rows + 1] - off[rows]
    a_sub = np.concatenate([a[off[r]:off[r + 1]] for r in rows]) if len(rows) else a[:0]
    off_sub = np.zeros(len(rows) + 1, np.int64)
    off_sub[1:] = np.cumsum(n)
    return s[rows], h[rows], a_sub, off_sub


def sf_spent_flags(a: np.ndarray, off: np.ndarray) -> np.ndarray:
    """For every legal move (action features `a`, segmented by `off`): it is a straight flush
    and a 4- or 5-card bomb is legal too. Networks that do not see the straight flushes left
    in the hand (before v1.16) spend the straight flush here too often; `train.py --keep-sf`
    makes self-play try the smaller bomb."""
    kind = 108  # after the 108 card bits: one-hot kind (12), key (16), number of cards (11)
    small = (a[:, kind + 8] > 0) & ((a[:, kind + 28 + 4] | a[:, kind + 28 + 5]) > 0)
    has_small = np.add.reduceat(small.astype(np.int64), off[:-1]) > 0
    return (a[:, kind + 9] > 0) & np.repeat(has_small, np.diff(off))


def segment_argmax(q: np.ndarray, off: np.ndarray) -> np.ndarray:
    b = len(off) - 1
    n = np.diff(off)
    seg = np.repeat(np.arange(b), n)
    order = np.lexsort((-q, seg))
    return order[off[:-1]] - off[:-1]


class BatchPolicy:
    def __init__(self, model, device="cpu"):
        self.model = model
        self.device = torch.device(device)

    @_no_grad
    def q_values(self, s, h, a, off) -> np.ndarray:
        d = self.device
        b = len(off) - 1
        if b == 0:
            return np.zeros(0, np.float32)
        idx = torch.from_numpy(np.repeat(np.arange(b), np.diff(off))).to(d)
        st = torch.from_numpy(np.ascontiguousarray(s)).to(d).float()
        ht = torch.from_numpy(np.ascontiguousarray(h)).to(d).float()
        at = torch.from_numpy(np.ascontiguousarray(a)).to(d).float()
        q = self.model(st, ht, at, idx)
        return q.float().cpu().numpy()

    def choose(self, s, h, a, off, epsilon=0.0, rng: np.random.Generator | None = None,
               top_k=0, epsilon_top=0.0, return_q=False):
        """Greedy choice with exploration: with probability `epsilon_top` a random move among the
        network's `top_k` best, and with probability `epsilon` a uniformly random legal move.
        With `return_q` also returns the network's value of each chosen move."""
        q = self.q_values(s, h, a, off)
        ch = choose_from_q(q, off, epsilon, rng, top_k, epsilon_top)
        if return_q:
            return ch, q[off[:-1] + ch]
        return ch


def choose_from_q(q, off, epsilon=0.0, rng: np.random.Generator | None = None, top_k=0, epsilon_top=0.0):
    """BatchPolicy.choose on values already computed (q for every legal move, segmented by off)."""
    ch = segment_argmax(q, off)
    if epsilon > 0 or (epsilon_top > 0 and top_k > 1):
        rng = rng or np.random.default_rng()
        n = np.diff(off)
        u = rng.random(len(ch))
        if epsilon_top > 0 and top_k > 1:
            near = np.nonzero((u < epsilon_top) & (n > 1))[0]
            for i in near:
                qi = q[off[i]:off[i + 1]]
                k = min(top_k, len(qi))
                best = np.argpartition(-qi, k - 1)[:k]
                ch[i] = int(best[int(rng.integers(k))])
            u = np.where(u < epsilon_top, 1.0, u - epsilon_top)
        explore = u < epsilon
        if explore.any():
            ch[explore] = (rng.random(explore.sum()) * n[explore]).astype(np.int64)
    return ch


# Hybrid belief-calibrated search settings (v1.14+):
# 1. Mid-game & Phase::Return close-decision rollout search via pure-Rust FastNet
#    (incremental T=1 per-seat LSTM + exact Solver leaf cutoff at `solver_leaf_cards`).
# 2. Endgame search (`cards_left <= cards`): full 324 belief logits + Sinkhorn IPF + 2-copy Bayes +
#    cross-suit bomb correlation (`bomb_gamma`) + root-cached SMC action-likelihood filtering
#    (`smc_oversample x worlds`, last `smc_last_k` plays) + exact alpha-beta minimax blended with Q.
# Full-stage belief-calibrated search settings (v1.15+):
# 1. Opening & early-midgame (`57..108` cards): 12-ply explicit tactical playout backed by
#    symmetrized 4-hand level-invariant `OracleValueHead` leaf evaluation + 2x SMC filtering.
# 2. Late-midgame (`29..56` cards) & `Phase::Return`: pure-Rust incremental-LSTM rollout +
#    20-card exact `Solver` leaf cutoff + Two-Stage Sequential Halving + 2x SMC filtering.
# 3. Endgame (`<= 28` cards): 48-world Two-Stage Sequential Halving + 2x SMC + bomb-clustered
#    Sinkhorn posterior + exact alpha-beta minimax blended with Q.
# v1.16.1: 32 / 40 / 48 sampled worlds (was 16 / 20 / 28): +0.044 ± 0.014 levels/round over 4,800
# unseen duplicate deals, about 1.5x the thinking time; 64 / 80 / 96 gained no more (+0.044 ± 0.015).
# Deep mode has the same worlds and its own wider gates (deep vs fast measured about even).
ENDGAME_FAST = {
    "cards": 28,
    "worlds": 48,
    "floor": 0.02,
    "bomb_gamma": 0.25,
    "max_nodes": 250_000,
    "prior": 0.25,
    "max_cands": 12,
    "q_gap": 1.2,
    "smc_oversample": 2,
    "smc_last_k": 6,
    "mid_rollout": True,
    "mid_max_cards": 108,
    "early_cards": 56,
    "early_close_gap": 0.08,
    "early_worlds": 32,
    "early_top_k": 3,
    "early_prior": 0.35,
    "early_margin_se": 0.85,
    "early_smc": 2,
    "early_oracle_plies": 12,
    "early_oracle_blend": 1.0,
    "mid_worlds": 40,
    "mid_top_k": 4,
    "mid_close_gap": 0.10,
    "mid_prior": 0.35,
    "mid_margin_se": 0.75,
    "mid_smc": 2,
    "solver_leaf_cards": 20,
    "search_return": True,
    "return_gap": 0.20,
}
ENDGAME_DEEP = {
    "cards": 30,
    "worlds": 48,
    "floor": 0.02,
    "bomb_gamma": 0.25,
    "max_nodes": 250_000,
    "prior": 0.25,
    "max_cands": 12,
    "q_gap": 1.0,
    "smc_oversample": 2,
    "smc_last_k": 6,
    "mid_rollout": True,
    "mid_max_cards": 108,
    "early_cards": 56,
    "early_close_gap": 0.09,
    "early_worlds": 32,
    "early_top_k": 4,
    "early_prior": 0.35,
    "early_margin_se": 0.85,
    "early_smc": 2,
    "early_oracle_plies": 12,
    "early_oracle_blend": 1.0,
    "mid_worlds": 40,
    "mid_top_k": 4,
    "mid_close_gap": 0.12,
    "mid_prior": 0.35,
    "mid_margin_se": 0.75,
    "mid_smc": 2,
    "solver_leaf_cards": 20,
    "search_return": True,
    "return_gap": 0.25,
}


def search_config(spec: str = "fast") -> dict:
    """A copy of ENDGAME_FAST / ENDGAME_DEEP with some settings changed, written as
    `fast:mid_worlds=32:early_close_gap=0.15` (used by evaluate.py and full_match.py)."""
    base, *over = spec.split(":")
    if base not in ("fast", "deep"):
        raise ValueError(f"search settings start with fast or deep, not {base}")
    cfg = dict(ENDGAME_DEEP if base == "deep" else ENDGAME_FAST)
    for kv in over:
        k, v = kv.split("=")
        if k not in cfg:
            raise ValueError(f"unknown search setting {k}; known: {', '.join(cfg)}")
        cfg[k] = v in ("1", "true") if isinstance(cfg[k], bool) else type(cfg[k])(float(v))
    return cfg


# --------------------------------------------------------------------- the rule layer
# The rule layer (理牌 + 出牌规则) lives in the Rust core (src/rules.rs): it breaks the hand
# into the groups it can be played in (how many hands it takes to empty it, how many lonely
# cards are stuck in it, whether a move breaks a bomb or a straight flush) and scores every
# legal move by the structure it leaves behind.
#
# The network judges the position but does not see that structure, so the two are mixed:
# `weight` is how much the rules may say (0 = the network alone, 1 = the rules alone).
RULE_WEIGHTS = {
    "hands": 1.0,        # every hand less in the rest of the hand
    "dead": 0.5,         # every lonely card less
    "bomb": 0.5,         # every bomb card broken
    "sf": 0.25,          # every straight-flush card broken
    "go_out": 4.0,       # going out at once
    "small_lead": 0.3,   # leading with a small card
    "small_follow": 0.2, # following with a small card
    "keep_bomb": 1.0,    # keeping the bombs when an opponent is close
    "pass": 1.5,         # giving up the lead
}

# The rule layer of the play modes:
#   weight      how much the rules may say (0 = the network alone, 1 = the rules alone)
#   hard_margin how far the best rule move must be ahead of the second one before it is
#               played without asking the network (0 = never let the rules play alone)
#   gate_search whether the search may be skipped when the rules and the network agree
#   tribute_rule whether 还贡 (the tribute return) is decided by the rule (src/treturn.rs)
#
# ⚠️ `tribute_rule` is NOT a play-strength knob, it is a cost control: the search for the
# 还贡 decision needs 43-147 s (measured) and its result is never used -- the server gives
# up after AI_THINK_LIMIT (30 s) and plays the network's quick value instead, and on the six
# positions measured the search did not change the network's move at all. So the rule plays
# there whatever the play mode is. Turn it off with {"tribute_rule": False} to get the old
# path (a burnt minute of CPU and a 30 s stall per 还贡) back.
RULE_OFF = {"weight": 0.0, "hard_margin": 0.0, "gate_search": False, "tribute_rule": True}
RULE_FUSED = {"weight": 0.35, "hard_margin": 3.0, "gate_search": True, "tribute_rule": True}
RULE_ONLY = {"weight": 1.0, "hard_margin": 0.0, "gate_search": True, "tribute_rule": True}


def _norm(v):
    """The candidate values scaled to 0..1 (all zeros when they are all the same)."""
    v = np.asarray(v, np.float32)
    if v.size == 0:
        return v
    lo = float(v.min())
    hi = float(v.max())
    if hi - lo < 1e-6:
        return np.zeros_like(v)
    return (v - lo) / (hi - lo)


def fuse_values(q, rule_scores, weight):
    """The network's value and the rule score of every candidate, mixed.

    Both are scaled to 0..1 first, so `weight` is exactly "how much the rules may say":
    0 leaves the network's order untouched, 1 lets the rules decide alone, and in between
    the rules break the network's near-ties.
    """
    if not weight or rule_scores is None:
        return np.asarray(q, np.float32)
    zq = _norm(q)
    zr = _norm(rule_scores)
    return (1.0 - weight) * zq + weight * zr


def _attach_oracle_dict(fnet: "_core.FastNet", od: dict):
    def lin(p):
        w = np.ascontiguousarray(od[p + ".weight"], dtype=np.float32)
        b = np.ascontiguousarray(od[p + ".bias"], dtype=np.float32)
        return (w.ravel().tolist(), b.ravel().tolist(), int(w.shape[0]), int(w.shape[1]))

    def ln(p):
        w = np.ascontiguousarray(od[p + ".weight"], dtype=np.float32)
        b = np.ascontiguousarray(od[p + ".bias"], dtype=np.float32)
        return (w.ravel().tolist(), b.ravel().tolist())

    fnet.set_oracle(lin("fc0"), ln("ln0"), lin("fc1"), ln("ln1"), lin("fc2"))


def build_fastnet(model) -> "_core.FastNet | None":
    """Construct pure-Rust `_core.FastNet` from either PyTorch `GuandanNet` or `NumpyNet`.
    Returns `None` for non-LSTM or oracle architectures."""
    try:
        if hasattr(model, "state_dict"):
            cfg = model.cfg.to_dict() if hasattr(model.cfg, "to_dict") else dict(model.cfg)
            if cfg.get("arch", "lstm") != "lstm" or cfg.get("oracle", False):
                return None
            sd = model.state_dict()

            def arr(k):
                return np.ascontiguousarray(sd[k].detach().float().cpu().numpy(), dtype=np.float32)

            w_ih = arr("lstm.weight_ih_l0")
            w_hh = arr("lstm.weight_hh_l0")
            b_lstm = arr("lstm.bias_ih_l0") + arr("lstm.bias_hh_l0")
            l = int(w_hh.shape[1])
            hist_len = int(cfg.get("hist_len", 24))

            def collect_lin(prefix):
                keys = [k[:-len(".weight")] for k in sd if k.startswith(prefix + ".") and k.endswith(".weight")]
                keys.sort(key=lambda k: [int(x) for x in re.findall(r"\d+", k[len(prefix):])])
                out = []
                for k in keys:
                    w = arr(k + ".weight")
                    b = arr(k + ".bias")
                    out.append((w.ravel().tolist(), b.ravel().tolist(), int(w.shape[0]), int(w.shape[1])))
                return out

            s_mlp = collect_lin("state_mlp")
            head = collect_lin("head")
            belief = None
            if "belief.weight" in sd:
                bw = arr("belief.weight")
                bb = arr("belief.bias")
                belief = (bw.ravel().tolist(), bb.ravel().tolist(), int(bw.shape[0]), int(bw.shape[1]))
            fnet = _core.FastNet(l, hist_len, w_ih.ravel().tolist(), w_hh.ravel().tolist(),
                                 b_lstm.ravel().tolist(), s_mlp, head, belief)
            if "oracle_head.fc0.weight" in sd:
                od = {k[len("oracle_head."):]: arr(k) for k in sd if k.startswith("oracle_head.")}
                _attach_oracle_dict(fnet, od)
            return fnet

        # NumpyNet path (weights stored transposed as [n_in, n_out])
        cfg = getattr(model, "cfg", {})
        if cfg.get("arch", "lstm") != "lstm" or cfg.get("oracle", False):
            return None
        w_ih = np.ascontiguousarray(model.w_ih.T, dtype=np.float32)
        w_hh = np.ascontiguousarray(model.w_hh.T, dtype=np.float32)
        b_lstm = np.ascontiguousarray(model.b, dtype=np.float32)
        l = int(model.L)
        hist_len = int(cfg.get("hist_len", 24))
        s_mlp = [(np.ascontiguousarray(wt.T, np.float32).ravel().tolist(),
                  np.ascontiguousarray(b, np.float32).ravel().tolist(),
                  int(wt.shape[1]), int(wt.shape[0])) for wt, b in model.state_mlp]
        head = [(np.ascontiguousarray(wt.T, np.float32).ravel().tolist(),
                 np.ascontiguousarray(b, np.float32).ravel().tolist(),
                 int(wt.shape[1]), int(wt.shape[0])) for wt, b in model.head]
        belief = None
        if getattr(model, "belief", None) is not None:
            bwt, bb = model.belief
            bw = np.ascontiguousarray(bwt.T, np.float32)
            belief = (bw.ravel().tolist(), np.ascontiguousarray(bb, np.float32).ravel().tolist(),
                      int(bw.shape[0]), int(bw.shape[1]))
        fnet = _core.FastNet(l, hist_len, w_ih.ravel().tolist(), w_hh.ravel().tolist(),
                             b_lstm.ravel().tolist(), s_mlp, head, belief)
        if getattr(model, "oracle_head", None) is not None:
            _attach_oracle_dict(fnet, model.oracle_head)
        return fnet
    except Exception:
        return None


class GameAgent:
    """Wraps a model for single-game decisions in the battle server. Both PyTorch and portable
    (PyTorch-free) builds share the pure-Rust `_core.FastNet` engine for fast CPU inference,
    incremental-LSTM mid-game/return rollout search, SMC belief filtering, and exact endgame search.

    `rule` is the rule layer's setting (see RULE_OFF / RULE_FUSED / RULE_ONLY): how much the
    rules may say, when they may play without the network, and whether the search may be
    skipped when the rules and the network agree."""

    def __init__(self, path_or_model, device="cpu", search: dict | None = None, endgame: dict | None = None,
                 rule: dict | None = None, search_budget: float | None = None):
        self.endgame = endgame
        self.rule = dict(rule) if rule else dict(RULE_OFF)
        self.rule_weights = dict(self.rule.get("weights", RULE_WEIGHTS))
        # 还贡 is decided by the rule (src/treturn.rs) unless it is turned off
        self.tribute_rule = bool(self.rule.get("tribute_rule", True))
        # the wall-clock budget of a search, in seconds (0 / None = no limit). The server
        # sets it below its own patience (AI_THINK_LIMIT): a search that answers in time is
        # used, one that does not is thrown away -- so the budget turns burnt CPU into an
        # answer the AI can actually play.
        self.search_budget = float(search_budget) if search_budget else 0.0
        self.numpy = torch is None
        if isinstance(path_or_model, str):
            if self.numpy:
                from .npnet import load_numpy_model
                self.model, self.meta = load_numpy_model(path_or_model)
            else:
                from .model import load_checkpoint
                self.model, self.meta = load_checkpoint(path_or_model, device)
            self.path = path_or_model
        else:
            self.model, self.meta, self.path = path_or_model, {}, None
            self.numpy = not hasattr(self.model, "parameters")
        self.fastnet = build_fastnet(self.model)
        self.threads = max(1, min(8, (os.cpu_count() or 4) // 2))
        self.searcher = None
        if self.numpy:
            return
        self.device = torch.device(device)
        self.model.eval()
        if search:
            from .search import SearchAgent
            self.searcher = SearchAgent(self.model, device, **search)

    def _forward(self, game: "_core.Game", want_belief: bool = False):
        """Single forward pass returning (moves, q, belief_logits_list_or_None)."""
        if self.fastnet is not None and (self.numpy or self.device.type == "cpu"):
            moves, q_list, lg = self.fastnet.evaluate_game(game, want_belief)
            return moves, np.asarray(q_list, np.float32), lg
        moves = game.legal_moves()
        s, h, a, n = game.encode()
        if self.numpy:
            st = np.frombuffer(bytes(s), np.uint8).reshape(1, STATE_DIM)
            ht = np.frombuffer(bytes(h), np.uint8).reshape(1, HIST_LEN, HIST_DIM)
            at = np.frombuffer(bytes(a), np.uint8).reshape(n, ACTION_DIM)
            z = self.model.encode_state(st, ht)
            q = self.model.score(z, at)
            lg = None
            if want_belief and getattr(self.model, "belief", None) is not None:
                lg = np.asarray(self.model.belief_logits(z)[0], np.float32).tolist()
            return moves, q, lg
        return moves, *self._forward_torch(s, h, a, n, want_belief)

    @_no_grad
    def _forward_torch(self, s, h, a, n, want_belief: bool):
        d = self.device
        st = torch.frombuffer(bytearray(s), dtype=torch.uint8).view(1, STATE_DIM).to(d).float()
        ht = torch.frombuffer(bytearray(h), dtype=torch.uint8).view(1, HIST_LEN, HIST_DIM).to(d).float()
        at = torch.frombuffer(bytearray(a), dtype=torch.uint8).view(n, ACTION_DIM).to(d).float()
        z = self.model.encode_state(st, ht)
        q = self.model.score(z.expand(n, -1), at).float().cpu().numpy()
        lg = None
        if want_belief and getattr(self.model.cfg, "belief", False):
            lg = self.model.belief_logits(z)[0].float().cpu().numpy().tolist()
        return q, lg

    def quick_move(self, game: "_core.Game"):
        """The network's move without any search: one forward pass, milliseconds. It is the
        fallback when the search does not finish in time (see room.AI_THINK_LIMIT)."""
        mv, _ = self.choose_with_info(game, quick=True)
        return mv

    def evaluate(self, game: "_core.Game"):
        """Returns [(move, q)] sorted by q descending, where move = (kind, key, cards).
        q is in units of 3 levels (multiply by 3 for expected level change)."""
        if self.searcher is not None:
            return [(m, sc / 3.0) for m, sc, _, _ in self.searcher.evaluate(game)]
        moves, q, _ = self._forward(game, want_belief=False)
        order = np.argsort(-q)
        return [(moves[i], float(q[i])) for i in order]

    def choose(self, game):
        return self.choose_with_info(game)[0]

    def choose_with_info(self, game, quick: bool = False):
        """The move the AI plays and why (the battle server shows the reason in the teaching
        view).

        The network proposes a move, the rule layer (guandan_core.rules, see src/rules.rs)
        mixes its own view of the hand's structure into the choice, the search improves on it
        when the round is nearly over, and the playing strategy (guandan_core.strategy, see
        src/strategy.rs) vetoes the moves that would feed an opponent or steal the partner's
        lead.

        还贡 (the tribute return) is decided by the rule alone (guandan_core.treturn, see
        src/treturn.rs): the network's search for it is far slower than the server's patience
        and never changes the network's move.

        `quick` skips the search: the network's move plus the strategy, in milliseconds.
        The torch search agent (only used by the offline evaluation scripts) plays the plain
        network move, without the strategy.
        """
        if self.searcher is not None:
            ranked = self.evaluate(game)
            mv = ranked[0][0]
            return mv, {"source": "search", "reason": {"code": "search"}, "alts": []}
        eg = self.endgame
        rl = self.rule
        weight = float(rl.get("weight", 0.0))
        hard_margin = float(rl.get("hard_margin", 0.0))
        gate_search = bool(rl.get("gate_search", False))
        ph = game.phase
        cl = game.cards_left()
        in_eg = bool(eg and ph == 1 and cl <= eg["cards"])
        early_c = eg.get("early_cards", 56) if eg else 56
        max_mid_c = (eg.get("mid_max_cards", 56) if (self.fastnet is not None and self.fastnet.has_oracle()) else early_c) if eg else 56
        in_mid = bool(eg and not in_eg and self.fastnet is not None and eg.get("mid_rollout", False)
                      and (ph == 0 or (ph == 1 and cl <= max_mid_c)))
        moves = game.legal_moves()
        if not len(moves):
            return (0, 0, []), {"source": "net", "reason": {"code": "forced"}, "alts": [], "why": None}

        # 还贡 (the tribute return, phase 0): the rule version (src/treturn.rs) returns the
        # smallest card that does not break a bomb / straight / tube / plate, in microseconds.
        # The network's search for the same decision needs 43-147 s and never changes the
        # network's move (measured on six positions), and the server gives up on it after
        # AI_THINK_LIMIT anyway -- so it is pure burnt CPU and a 30 s stall per 还贡.
        if ph == 0 and self.tribute_rule:
            mv = _core.rule_return_choice(game)
            if mv is not None:
                return mv, {"source": "tribute", "reason": {"code": "tribute_rule"}, "alts": [], "why": None}

        # the rule layer: it does not touch the network, so it is cheap
        rule = None
        if weight > 0:
            rule = _core.rule_evaluate(game, game.current, [tuple(m) for m in moves],
                                        self.rule_weights, hard_margin)
            if rule["hard"] is not None:
                # the rules are sure enough: play it without asking the network
                scores = np.asarray(rule["scores"], np.float32)
                return self.apply_strategy(game, moves, scores, int(rule["hard"]), "rule", None,
                                           values=scores,
                                           display=[float(x) for x in scores],
                                           value_kind="rule", rule=rule)

        # the belief about the hidden hands is needed by the strategy (to judge whether an
        # opponent can beat a type), so it is always asked for
        moves, q, lg = self._forward(game, want_belief=True)
        if not len(moves):
            return (0, 0, []), {"source": "net", "reason": {"code": "forced"}, "alts": [], "why": None}
        net = int(np.argmax(q))
        chosen = net
        source = "net"
        values = np.asarray(q, np.float32)
        if rule is not None:
            # the rules and the network are mixed: the rules may break the network's
            # near-ties (or overrule it, when their weight is the bigger one)
            values = fuse_values(q, rule["scores"], weight)
            chosen = int(np.argmax(values))
            if chosen != net:
                source = "rule"
        if len(moves) > 1 and eg and not quick and not self._skip_search(rule, net, chosen):
            ql = (q * 3.0).tolist()
            th = eg.get("threads", self.threads)
            try:
                if in_eg:
                    smc_ov = eg.get("smc_oversample", 1)
                    if self.fastnet is not None and smc_ov > 1:
                        i = self.fastnet.endgame_choose_smc(
                            game,
                            net,
                            ql,
                            lg,
                            cards=eg["cards"],
                            worlds=eg["worlds"],
                            floor=eg.get("floor", 0.02),
                            bomb_gamma=eg.get("bomb_gamma", 0.25),
                            max_nodes=eg.get("max_nodes", 250_000),
                            margin=eg.get("margin", 0.0),
                            prior=eg.get("prior", 0.25),
                            max_cands=eg.get("max_cands", 12),
                            q_gap=eg.get("q_gap", 1.2),
                            smc_oversample=smc_ov,
                            smc_last_k=eg.get("smc_last_k", 6),
                            threads=th,
                            seed=random.getrandbits(63),
                            max_seconds=self.search_budget,
                        )
                    else:
                        i = game.endgame_choose(
                            net,
                            None,
                            cards=eg["cards"],
                            worlds=eg["worlds"],
                            floor=eg.get("floor", 0.02),
                            max_nodes=eg.get("max_nodes", 250_000),
                            margin=eg.get("margin", 0.0),
                            threads=th,
                            seed=random.getrandbits(63),
                            belief_logits=lg,
                            q_levels=ql,
                            prior=eg.get("prior", 0.25),
                            max_cands=eg.get("max_cands", 12),
                            q_gap=eg.get("q_gap", 1.2),
                            bomb_gamma=eg.get("bomb_gamma", 0.25),
                            max_seconds=self.search_budget,
                        )
                    if i is not None:
                        chosen = i
                        source = "search"
                elif in_mid:
                    is_open = (ph == 1 and cl > early_c)
                    sec_q = float(np.partition(q, -2)[-2]) * 3.0
                    gap_lim = eg.get("return_gap", 0.20) if ph == 0 else (eg.get("early_close_gap", 0.08) if is_open else eg.get("mid_close_gap", 0.08))
                    if float(q[net]) * 3.0 - sec_q <= gap_lim:
                        i = self.fastnet.rollout_choose(
                            game,
                            net,
                            ql,
                            lg,
                            min_cards=eg["cards"] + 1,
                            max_cards=max_mid_c,
                            worlds=eg.get("early_worlds", 16) if is_open else eg.get("mid_worlds", 16),
                            top_k=eg.get("early_top_k", 3) if is_open else eg.get("mid_top_k", 3),
                            close_gap=eg.get("mid_close_gap", 0.08),
                            max_cand_gap=eg.get("mid_max_cand_gap", 0.45),
                            prior=eg.get("early_prior", 0.35) if is_open else eg.get("mid_prior", 0.35),
                            margin_se=eg.get("early_margin_se", 0.85) if is_open else eg.get("mid_margin_se", 0.75),
                            floor=eg.get("floor", 0.02),
                            bomb_gamma=eg.get("bomb_gamma", 0.25),
                            solver_leaf_cards=eg.get("solver_leaf_cards", 18),
                            search_return=eg.get("search_return", True),
                            return_gap=eg.get("return_gap", 0.20),
                            return_top_k=eg.get("return_top_k", 4),
                            smc_oversample=eg.get("early_smc", 2) if is_open else eg.get("mid_smc", 1),
                            smc_last_k=eg.get("smc_last_k", 6),
                            threads=th,
                            seed=random.getrandbits(63),
                            early_cards=early_c,
                            early_close_gap=eg.get("early_close_gap", 0.08),
                            oracle_plies=eg.get("oracle_plies", 0),
                            oracle_blend=eg.get("oracle_blend", 0.0),
                            early_oracle_plies=eg.get("early_oracle_plies", 12),
                            early_oracle_blend=eg.get("early_oracle_blend", 1.0),
                            max_seconds=self.search_budget,
                        )
                        if i is not None:
                            chosen = i
                            source = "search"
            except Exception:
                pass  # the network's move is always a safe fallback
        return self.apply_strategy(game, moves, q, chosen, source, lg, values=values,
                                   display=[float(x) * 3.0 for x in q],
                                   value_kind="levels", rule=rule)

    def _skip_search(self, rule, net, chosen) -> bool:
        """Whether the search can be skipped: when the rules and the network agree on the
        move, the search (which is what costs the CPU) rarely finds anything better.

        Only when the rule layer is on and the gate is open."""
        if not self.rule.get("gate_search") or rule is None:
            return False
        return int(rule["chosen"]) == int(chosen)

    def apply_strategy(self, game, moves, q, preferred, source, lg, values=None,
                       display=None, value_kind="levels", rule=None):
        """The playing strategy on top of the network / the search (see src/strategy.rs).

        `values` is the score the strategy picks the move by (the network's value mixed with
        the rule score); `q` is the network's value, which the table shows.

        `display` are the same scores in the units they are shown in (the network's expected
        level gain, or the rule score — `value_kind` says which); `rule` is the rule layer's
        own verdict, when the rules are on.

        Returns (move, info). `info` describes why the move was played and what the strategy
        thought of the other moves: the battle server shows it in the teaching view.
        `info["why"]` holds the numbers behind the decision (see guandan.explain)."""
        disp = list(display) if display is not None else [float(x) * 3.0 for x in q]
        if len(moves) <= 1:
            why = explain.build_why(game, moves, disp, min(preferred, len(moves) - 1),
                                    value_kind, rule)
            return moves[preferred], {"source": source, "reason": {"code": "forced"},
                                      "alts": [], "why": why}
        vals = list(q) if values is None else list(values)
        try:
            res = _core.apply_strategy(
                game, game.current, [tuple(m) for m in moves], [float(x) for x in vals],
                preferred, list(lg) if lg is not None else None, seed=random.getrandbits(63))
        except Exception:
            traceback.print_exc()
            why = explain.build_why(game, moves, disp, int(preferred), value_kind, rule)
            return moves[preferred], {"source": source, "reason": {"code": source},
                                      "alts": [], "why": why}
        chosen = int(res["chosen"])
        verdicts = res["verdicts"]
        reason = {"code": source}
        v = verdicts[chosen]
        if v.get("code") and v["code"] != "ok":
            reason = dict(v)
        if chosen != preferred:
            pv = verdicts[preferred]
            reason = dict(reason)
            reason["code"] = "alt"
            reason["veto"] = dict(pv) if pv.get("code") and pv["code"] != "ok" else None
        alts = []
        for i in np.argsort(-np.asarray(vals))[:5]:
            i = int(i)
            if i == chosen:
                continue
            vi = verdicts[i]
            alts.append({
                "kind": int(moves[i][0]), "key": int(moves[i][1]), "cards": list(moves[i][2]),
                "q": round(float(disp[i]), 3),
                "veto": dict(vi) if vi.get("code") and vi["code"] != "ok" else None,
            })
        why = explain.build_why(game, moves, disp, chosen, value_kind, rule)
        return moves[chosen], {"source": source, "reason": reason, "alts": alts, "why": why}


class RuleAgent:
    """The pure rule player: no network, no search, no model file at all.

    The rules (see src/rules.rs) decide every move; the playing strategy (src/strategy.rs)
    still vetoes the moves that would feed an opponent or steal the partner's lead. This is
    the cheapest way to play: one rule evaluation per move and nothing else.
    """

    def __init__(self, rule: dict | None = None):
        self.rule = dict(rule) if rule else dict(RULE_ONLY)
        self.rule_weights = dict(self.rule.get("weights", RULE_WEIGHTS))
        self.endgame = None
        self.fastnet = None
        self.searcher = None
        self.model = None
        self.meta = {}
        self.path = None
        self.threads = 1
        self.numpy = True

    def choose_with_info(self, game, quick: bool = False):
        """The move the rules play and why."""
        moves = game.legal_moves()
        if not len(moves):
            return (0, 0, []), {"source": "rule", "reason": {"code": "forced"}, "alts": [],
                                "why": None}
        r = _core.rule_evaluate(game, game.current, [tuple(m) for m in moves], self.rule_weights, 0.0)
        scores = np.asarray(r["scores"], np.float32)
        chosen = int(r["chosen"])
        # the strategy still has the last word (it may veto the move the rules like)
        res = _core.apply_strategy(
            game, game.current, [tuple(m) for m in moves], [float(x) for x in scores],
            chosen, None, seed=random.getrandbits(63))
        picked = int(res["chosen"])
        verdicts = res["verdicts"]
        reason = {"code": "rule"}
        v = verdicts[picked]
        if v.get("code") and v["code"] != "ok":
            reason = dict(v)
        if picked != chosen:
            reason = dict(reason)
            reason["code"] = "alt"
            pv = verdicts[chosen]
            reason["veto"] = dict(pv) if pv.get("code") and pv["code"] != "ok" else None
        alts = []
        for i in np.argsort(-scores)[:5]:
            i = int(i)
            if i == picked:
                continue
            vi = verdicts[i]
            alts.append({
                "kind": int(moves[i][0]), "key": int(moves[i][1]), "cards": list(moves[i][2]),
                "q": round(float(scores[i]), 3),
                "veto": dict(vi) if vi.get("code") and vi["code"] != "ok" else None,
            })
        why = explain.build_why(game, moves, [float(x) for x in scores], picked, "rule", r)
        return moves[picked], {"source": "rule", "reason": reason, "alts": alts, "why": why}

    def quick_move(self, game):
        return self.choose_with_info(game, quick=True)[0]

    def evaluate(self, game):
        """[(move, value)] sorted by value descending (the value is the rule score)."""
        moves = game.legal_moves()
        if not len(moves):
            return []
        r = _core.rule_evaluate(game, game.current, [tuple(m) for m in moves], self.rule_weights, 0.0)
        scores = r["scores"]
        order = sorted(range(len(moves)), key=lambda i: -scores[i])
        return [(moves[i], float(scores[i])) for i in order]


def rule_move(game):
    moves = game.legal_moves()
    return moves[game.rule_choice()]
