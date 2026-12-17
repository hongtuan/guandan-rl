"""How much does the rule layer change the AI, and what does it cost?

The rule layer (src/rules.rs) breaks the hand into the groups it can be played in and
scores every legal move by the structure it leaves behind. It is mixed with the network's
value; `weight` is how much the rules may say (0 = the network alone, 1 = the rules
alone).

This script measures it with the project's own yardstick: duplicate deals (every deal is
played twice with the teams swapped, so the luck of the cards cancels out).

    python scripts/rule_eval.py python/guandan/models/guandan-medium.pt --deals 1000
    python scripts/rule_eval.py model.pt --deals 4000 --seed 11082 --batch 128
"""
from __future__ import annotations

import argparse
import sys
import time

from guandan.agents import RULE_WEIGHTS
from guandan.duplicate import NetPlayer, RuleNetPlayer, RulePlayer, duplicate_match
from guandan.model import load_checkpoint


def main() -> int:
    ap = argparse.ArgumentParser(description="Measure the rule layer (src/rules.rs) against "
                                             "the network on duplicate deals.")
    ap.add_argument("model", help="checkpoint path")
    ap.add_argument("--deals", type=int, default=1000, help="deals (each played twice)")
    ap.add_argument("--seed", type=int, default=11082)
    ap.add_argument("--batch", type=int, default=64, help="deals played side by side")
    ap.add_argument("--weights", default="0,0.35,0.7,1.0",
                    help="the rule weights to measure (0 = the network alone)")
    ap.add_argument("--hard-margin", type=float, default=0.0,
                    help="how far the best rule move must be ahead to be played without the network")
    ap.add_argument("--max-seconds", type=float, default=0.0, help="stop after this many seconds")
    args = ap.parse_args()

    m, _ = load_checkpoint(args.model, "cpu")
    opp = RulePlayer()
    base = None
    for w in [float(x) for x in args.weights.split(",")]:
        player = (NetPlayer(m, "cpu") if w <= 0 else
                  RuleNetPlayer(m, "cpu", weight=w, hard_margin=args.hard_margin))
        t0 = time.time()
        r = duplicate_match(player, opp, deals=args.deals, seed=args.seed, batch=args.batch,
                            max_seconds=args.max_seconds or None)
        if base is None:
            base = r["score"]
        print(f"weight {w:4.2f}: score {r['score']:+.3f} ± {r['score_se']:.3f} levels/round  "
              f"win {r['win_rate'] * 100:5.2f}% ± {r['win_rate_se'] * 100:.2f} pp  "
              f"({r['deals']} deals, {r['seconds']:.0f}s, diff {r['score'] - base:+.3f})",
              flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
