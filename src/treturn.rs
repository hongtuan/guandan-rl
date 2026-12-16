//! 还贡（`Phase::Return`）时该还哪张牌 —— 规则版。
//!
//! 背景：还贡这一步原本交给"神经网络 + 多世界推演搜索"，是整局最慢的一步 ——
//! 桌上有 108 张牌时，每个候选都要在 80 个采样世界里把整局推演一遍，实测单次决策
//! 50～130 秒，而且 Rust 侧的搜索**无法中断**，超时后线程仍在满负荷烧 CPU。
//!
//! 这里用五条纯规则代替它（规则来自牌桌使用者的要求）：
//!
//! 1. 还一张符合规则的最小单张；
//! 2. 没有单张，就拆一个点数小点的对子或三同张；
//! 3. 组合成三连对的多出来的一张单牌（拆对子/三同张时优先用它）；
//! 4. 不要拆炸弹；
//! 5. 不要拆自己的龙（同花顺）。
//!
//! 关键实现细节：**"拆了什么"用结构集合的差分来判断，而不是用张数硬猜。**
//! 把候选牌拿掉之后重算一次手牌结构（炸弹 / 顺子 / 三连对 / 钢板 / 同花顺），
//! 哪些结构消失了就是"被拆了"。这样规则 3（三连对里多出来的那张）自然成立：
//! 三连对用两张同点数，第三张拿掉以后三连对还在 ⇒ 这张牌什么都没拆。
//!
//! 候选集合直接用引擎的 `Game::return_options()`（点数 ≤ 10 且不是逢人配），
//! 所以选出来的牌**一定合法**，不需要再校验。

use crate::cards::*;
use crate::game::{Game, Phase};
use crate::moves::Move;

/// 手牌里能组成的结构（只看自然牌，逢人配单独算）。
///
/// 判据和引擎生成合法出牌时用的完全一致（见 `moves::Info` 与 `moves::gen_*`），
/// 所以这里说的"成型"就是引擎真的能出得出的牌型。
#[derive(Clone, Copy, Debug)]
pub struct Structs {
    /// 这个点数还能组出炸弹（4 张以上同点）。
    pub bomb: [bool; 13],
    /// 这个点数在某个顺子（5 张连牌）里。
    pub straight: [bool; 13],
    /// 这个点数在某个三连对（木板）里。
    pub tube: [bool; 13],
    /// 这个点数在某个钢板（二连三）里。
    pub plate: [bool; 13],
    /// 这张牌在某个同花顺（龙）里。
    pub sf: [[bool; 4]; 13],
}

/// 一张牌被拿掉之后会拆掉什么。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Damage {
    pub bomb: bool,
    pub sf: bool,
    pub tube: bool,
    pub plate: bool,
    pub straight: bool,
}

impl Damage {
    pub fn none() -> Damage {
        Damage { bomb: false, sf: false, tube: false, plate: false, straight: false }
    }
}

/// 手牌能组成的结构。`hand` 里的逢人配不计入 `cnt`，而是算进 `w`。
fn structures(hand: &Hand, level: u8) -> Structs {
    let wt = wild_type(level);
    let mut cnt = [0u8; 13];
    let mut sc = [[0u8; 4]; 13];
    let mut w = 0u8;
    for t in 0..52u8 {
        let c = hand[t as usize];
        if c == 0 {
            continue;
        }
        if t == wt {
            w += c;
        } else {
            let r = (t >> 2) as usize;
            cnt[r] += c;
            sc[r][(t & 3) as usize] += c;
        }
    }
    let mut s = Structs {
        bomb: [false; 13],
        straight: [false; 13],
        tube: [false; 13],
        plate: [false; 13],
        sf: [[false; 4]; 13],
    };
    // 炸弹：同点数 + 逢人配 ≥ 4（逢人配只有两张，最多补两张）。
    for r in 0..13usize {
        s.bomb[r] = cnt[r] + w >= 4;
    }
    // 顺子：5 个连续点数，每缺一张要一张逢人配补。
    for p in 0..10u8 {
        let mut need = 0u8;
        for i in 0..5u8 {
            let r = seq_rank(p + i) as usize;
            if cnt[r] == 0 {
                need += 1;
            }
        }
        if need <= w {
            for i in 0..5u8 {
                let r = seq_rank(p + i) as usize;
                if cnt[r] > 0 {
                    s.straight[r] = true;
                }
            }
        }
    }
    // 三连对（木板）：3 个连续点数，每格两张。
    for p in 0..12u8 {
        let mut need = 0u8;
        for i in 0..3u8 {
            let r = seq_rank(p + i) as usize;
            need += 2u8.saturating_sub(cnt[r]);
        }
        if need <= w {
            for i in 0..3u8 {
                let r = seq_rank(p + i) as usize;
                if cnt[r] > 0 {
                    s.tube[r] = true;
                }
            }
        }
    }
    // 钢板（二连三）：2 个连续点数，每格三张。
    for p in 0..13u8 {
        let mut need = 0u8;
        for i in 0..2u8 {
            let r = seq_rank(p + i) as usize;
            need += 3u8.saturating_sub(cnt[r]);
        }
        if need <= w {
            for i in 0..2u8 {
                let r = seq_rank(p + i) as usize;
                if cnt[r] > 0 {
                    s.plate[r] = true;
                }
            }
        }
    }
    // 同花顺（龙）：同一花色 5 张连牌。
    for suit in 0..4usize {
        for p in 0..10u8 {
            let mut need = 0u8;
            for i in 0..5u8 {
                let r = seq_rank(p + i) as usize;
                if sc[r][suit] == 0 {
                    need += 1;
                }
            }
            if need <= w {
                for i in 0..5u8 {
                    let r = seq_rank(p + i) as usize;
                    if sc[r][suit] > 0 {
                        s.sf[r][suit] = true;
                    }
                }
            }
        }
    }
    s
}

/// 拿掉一张牌会拆掉哪些结构（比较拿掉前后的结构集合）。
pub fn damage_of(hand: &Hand, level: u8, card: u8) -> Damage {
    let before = structures(hand, level);
    let mut after_hand = *hand;
    if after_hand[card as usize] > 0 {
        after_hand[card as usize] -= 1;
    }
    let after = structures(&after_hand, level);
    let r = rank_of(card) as usize;
    let s = suit_of(card) as usize;
    Damage {
        bomb: before.bomb[r] && !after.bomb[r],
        sf: before.sf[r][s] && !after.sf[r][s],
        tube: before.tube[r] && !after.tube[r],
        plate: before.plate[r] && !after.plate[r],
        straight: before.straight[r] && !after.straight[r],
    }
}

/// 优先级档位：数字越小越优先还。
///
/// 0 真正的单张（同点数只有一张，且不拆任何成型结构）—— 规则 1
/// 1 拆一个对子或三同张（不拆任何成型结构）—— 规则 2；
///    **三连对里多出来的那张也在这档**：拿掉它三连对还在（`dmg.tube` 为假），
///    所以规则 3 自然成立 —— 它是"拆三同张但不拆三连对"的那一张。
///    同档内按点数从小到大选，所以点数更小的对子/三同张优先。
/// 3 只拆了顺子
/// 4 拆了三连对或钢板
/// 5 拆了炸弹或同花顺（龙）—— 规则 4/5，最后才用
pub fn priority(dmg: Damage, n_same_rank: u8) -> u8 {
    if dmg.bomb || dmg.sf {
        5
    } else if dmg.tube || dmg.plate {
        4
    } else if dmg.straight {
        3
    } else if n_same_rank == 1 {
        0
    } else {
        1
    }
}

/// 自然牌里某个点数有几张（逢人配不算）。
fn natural_count(hand: &Hand, level: u8, rank: u8) -> u8 {
    let wt = wild_type(level);
    let mut n = 0;
    for t in 0..52u8 {
        if t == wt {
            continue;
        }
        if (t >> 2) == rank {
            n += hand[t as usize];
        }
    }
    n
}

/// 还贡时该还哪张牌。返回 `None` 表示没有可还的牌（手牌里只有逢人配等病态情况）。
///
/// 选法：先按档位（见 `priority`），同档再按点数从小到大；点数一样时取花色最小的，
/// 保证结果确定（同样的局面永远还同一张牌）。
pub fn return_choice(g: &Game) -> Option<Move> {
    if g.phase != Phase::Return {
        return None;
    }
    let p = g.current;
    let hand = &g.hands[p as usize];
    let lv = g.level;
    let options = g.return_options();
    if options.is_empty() {
        return None;
    }
    let mut best: Option<((u8, u8, u8), Move)> = None;
    for mv in options {
        let card = mv.cards[0];
        let r = rank_of(card);
        let dmg = damage_of(hand, lv, card);
        let n = natural_count(hand, lv, r);
        let key = (
            priority(dmg, n),
            strength(r, lv),
            suit_of(card),
        );
        if best.as_ref().map_or(true, |(k, _)| key < *k) {
            best = Some((key, mv));
        }
    }
    best.map(|(_, mv)| mv)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::game::Rules;

    /// 点数 0='2' .. 12='A'，花色 0=黑桃 1=红桃 2=梅花 3=方块
    fn c(rank: u8, suit: u8) -> u8 {
        ctype(rank, suit)
    }

    fn game_with(hand: &[u8], level: u8) -> Game {
        let mut g = Game::new(1, Rules::default());
        g.level = level;
        g.phase = Phase::Return;
        g.current = 0;
        let mut h = [0u8; 54];
        for &t in hand {
            h[t as usize] += 1;
        }
        g.hands[0] = h;
        g
    }

    fn chosen(g: &Game) -> u8 {
        return_choice(g).unwrap().cards[0]
    }

    #[test]
    fn returns_the_smallest_loose_single() {
        // 手牌：一张 9（孤张）、一对 4、一对 5 —— 孤张优先，且取最小的
        let g = game_with(&[c(7, 0), c(2, 0), c(2, 1), c(3, 0), c(3, 1)], 11);
        assert_eq!(chosen(&g), c(7, 0), "孤张 9 应该被还掉");
    }

    #[test]
    fn breaks_the_smallest_pair_when_there_is_no_single() {
        // 没有孤张：一对 4、一对 7、三张 6 —— 拆点数最小的对子（4）
        let g = game_with(&[c(2, 0), c(2, 1), c(6, 0), c(6, 1), c(5, 0), c(5, 1), c(5, 2)], 11);
        assert_eq!(chosen(&g), c(2, 0), "应该拆最小的一对 4");
    }

    #[test]
    fn uses_the_spare_of_a_tube_instead_of_breaking_it() {
        // 444 55 66（三连对 4-5-6）+ 多出来的一张 4 + 一对 9
        // 规则 3：应该还那张"多出来的 4"，三连对 4-5-6 不拆；
        // 规则 2：点数小优先 —— 一对 9 点数比 4 大，所以是 4 赢。
        let g = game_with(
            &[c(3, 0), c(3, 1), c(3, 2), c(4, 0), c(4, 1), c(5, 0), c(5, 1),
              c(8, 0), c(8, 1)],
            11,
        );
        let got = chosen(&g);
        assert_eq!(rank_of(got), 3, "应该还三连对里多出来的那张 4");
        assert!(!damage_of(&g.hands[0], 11, got).tube, "还掉它不能拆三连对");
    }

    #[test]
    fn a_smaller_pair_wins_over_the_spare_of_a_tube() {
        // 444 55 66 + 一对 3：点数 3 比 4 小，按规则 2 还一对 3
        let g = game_with(
            &[c(3, 0), c(3, 1), c(3, 2), c(4, 0), c(4, 1), c(5, 0), c(5, 1),
              c(1, 0), c(1, 1)],
            11,
        );
        assert_eq!(rank_of(chosen(&g)), 1, "点数小的一对 3 优先");
    }

    #[test]
    fn never_breaks_a_bomb_while_a_safe_card_exists() {
        // 四张 4（炸弹）+ 一张 9（孤张）：孤张在先；把孤张拿掉后再看，
        // 炸弹不能被拆（这里验证「炸弹里的牌不会被还」这条护栏在有别的牌时不生效）
        let g = game_with(&[c(2, 0), c(2, 1), c(2, 2), c(2, 3), c(7, 0)], 11);
        assert_eq!(chosen(&g), c(7, 0));
        // 只有炸弹时才会拆，而且要拆点数最小的
        let g = game_with(&[c(2, 0), c(2, 1), c(2, 2), c(2, 3), c(6, 0), c(6, 1), c(6, 2), c(6, 3)], 11);
        let got = chosen(&g);
        assert_eq!(rank_of(got), 2, "只有炸弹可拆时，拆点数最小的炸弹");
    }

    #[test]
    fn never_breaks_a_straight_flush() {
        // 黑桃 3-7 同花顺 + 一对 2：应该还 2，不能拆同花顺
        let g = game_with(
            &[c(1, 0), c(2, 0), c(3, 0), c(4, 0), c(5, 0), c(0, 0), c(0, 1)],
            11,
        );
        let got = chosen(&g);
        assert_eq!(rank_of(got), 0, "不能拆同花顺，应该还对子 2 里的 2");
    }

    #[test]
    fn keeps_the_level_card() {
        // 级牌 5（不是红桃）+ 一张孤张 9：级牌比 9 值钱，要留下
        let g = game_with(&[c(3, 0), c(7, 0)], 3);
        assert_eq!(chosen(&g), c(7, 0), "级牌不能被还");
    }

    #[test]
    fn the_result_is_deterministic() {
        let g = game_with(&[c(7, 0), c(2, 0), c(2, 1), c(3, 0), c(3, 1)], 11);
        assert_eq!(chosen(&g), chosen(&g));
    }

    #[test]
    fn the_choice_is_always_legal() {
        // 候选必须来自引擎的合法还贡集合
        let g = game_with(&[c(7, 0), c(2, 0), c(2, 1), c(11, 0), c(12, 0)], 11);
        let mv = return_choice(&g).unwrap();
        assert!(g.return_options().iter().any(|o| o.cards == mv.cards));
        assert!(rank_of(mv.cards[0]) <= 8, "还贡牌必须 10 或以下");
    }

    /// 随机牌局里的性质检查：合法、确定、护栏（不拆炸弹/同花顺/三连对/钢板/顺子，
    /// 除非一个安全牌都没有）。
    #[test]
    fn properties_over_random_games() {
        let mut rng = Rng::new(20261216);
        let mut checked = 0;
        for seed in 0..40u64 {
            let mut g = Game::new(seed, Rules::default());
            // 打完一局，再进入进贡还贡阶段
            for _ in 0..400 {
                if g.phase == Phase::RoundOver {
                    break;
                }
                let mv = g.legal_moves();
                if mv.is_empty() {
                    break;
                }
                let m = mv[rng.below(mv.len() as u64) as usize].clone();
                if g.apply(&m).is_err() {
                    break;
                }
            }
            g.next_round();
            if g.phase != Phase::Return {
                continue; // 抗贡
            }
            let options = g.return_options();
            if options.is_empty() {
                continue;
            }
            let mv = return_choice(&g).expect("还贡阶段一定有可还的牌");
            // 合法
            assert!(options.iter().any(|o| o.cards == mv.cards), "选的牌必须合法");
            // 确定
            assert_eq!(return_choice(&g).unwrap().cards, mv.cards, "同样的局面必须选同一张");
            // 护栏：只要有安全牌，就不能拆炸弹/同花顺/三连对/钢板/顺子
            let hand = &g.hands[g.current as usize];
            let lv = g.level;
            let safe: Vec<_> = options
                .iter()
                .filter(|o| {
                    let d = damage_of(hand, lv, o.cards[0]);
                    !(d.bomb || d.sf || d.tube || d.plate || d.straight)
                })
                .collect();
            if !safe.is_empty() {
                let d = damage_of(hand, lv, mv.cards[0]);
                assert!(
                    !(d.bomb || d.sf || d.tube || d.plate || d.straight),
                    "有安全牌时不该拆结构：seed {} 手牌 {:?} 选了 {}",
                    seed, hand_to_vec(hand), mv.cards[0]
                );
            }
            checked += 1;
        }
        assert!(checked >= 10, "应该采到足够的还贡局面，实际 {}", checked);
    }
}
