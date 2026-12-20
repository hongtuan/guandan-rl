"""A single game table: seats (human / AI), turn loop, timers, hints and per-player views."""
from __future__ import annotations

import asyncio
import random
import secrets
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from .. import _core
from .. import explain
from .. import scoring
from ..agents import GameAgent, RuleAgent, ENDGAME_FAST, ENDGAME_DEEP, RULE_FUSED
from . import accounts
from . import history
from . import perm

PHASE_RETURN, PHASE_PLAY, PHASE_ROUND_OVER, PHASE_MATCH_OVER = 0, 1, 2, 3
KIND_PASS, KIND_TRIBUTE = 0, 11
# the card type of the big joker (the small one is 52)
BIG_JOKER = 53
# how many kinds of combination the engine knows (see src/moves.rs)
NUM_KINDS = 12
BOMB_KINDS = (8, 9, 10)

_executor = ThreadPoolExecutor(max_workers=2)      # hints and reviews
_ai_executor = ThreadPoolExecutor(max_workers=4)    # the AI's search (kept apart so that a
#                                                    # hanging search cannot starve the hints)
_agents: dict[tuple, GameAgent] = {}

# "deep": the network proposes candidates and search tests them in sampled worlds
SEARCH_SETTINGS = {"top_k": 5, "samples": 24, "depth": 14}

# The AI must never keep the table waiting forever: if its search does not finish within this
# many seconds the network's quick (no-search) move is played instead.
AI_THINK_LIMIT = 30.0
# The wall-clock budget of a search (the Rust side gives up and keeps the network's move).
# It sits below AI_THINK_LIMIT on purpose: a search that answers in time is **used**, one
# that does not is thrown away -- so the budget turns burnt CPU into an answer the AI plays.
SEARCH_BUDGET = AI_THINK_LIMIT - 5.0
# How long before the deadline the other players are told that somebody is slow.
TIMEOUT_WARN_AT = 10.0
# The limits a room's turn clock may be set to (0 = no limit).
TIMEOUT_MIN, TIMEOUT_MAX = 5, 600
# How long a move of a recording stays on the table when the recording is played back.
TAPE_DELAY = 3.0


def get_agent(path: str, think: str = "fast") -> GameAgent:
    # "fast" / "deep": the network plays the move and switches to the exact endgame search
    # near the end of a round; "deep" searches earlier and with more sampled deals. (The
    # play-out search of SEARCH_SETTINGS loses to the plain network once the network is
    # strong, so it is no longer used when playing.)
    # "fused": the same, but the rule layer (src/rules.rs) is mixed into the choice and the
    # search is skipped when the rules and the network agree.
    # "rule": the rules alone -- no model, no network, no search (the cheapest way to play).
    key = (path, think)
    if key not in _agents:
        if think == "rule":
            _agents[key] = RuleAgent()
        elif think == "fused":
            _agents[key] = GameAgent(path, "cpu", endgame=dict(ENDGAME_FAST), rule=dict(RULE_FUSED),
                                     search_budget=SEARCH_BUDGET)
        else:
            eg = ENDGAME_DEEP if think == "deep" else ENDGAME_FAST
            _agents[key] = GameAgent(path, "cpu", endgame=dict(eg), search_budget=SEARCH_BUDGET)
    return _agents[key]


class Seat:
    def __init__(self, index, kind, model=None, name="", user=None, token=None):
        self.index = index
        self.kind = kind  # 'human' | 'ai'
        self.model = model  # checkpoint path for AI seats
        self.name = name
        self.token = token
        self.user = user  # 坐这个位置的微信账号（uid）；游客是 None
        self.connections: set = set()
        self.ready = False

    @property
    def taken(self):
        return self.token is not None

    @property
    def connected(self):
        return bool(self.connections)


class Room:
    def __init__(self, mode: str, seats: list[dict], hint_model: str | None, timeout: int = 20,
                 ai_speed: float = 1.0, seed: int | None = None, length: str = "full", think: str = "fast",
                 scoring_name: str = "none", record_history: bool = False,
                 room_id: str | None = None, owner_user: str | None = None):
        assert mode in ("teach", "real")
        assert length in ("quick", "full")
        self.id = room_id or secrets.token_hex(3)
        self.mode = mode
        self.length = length  # quick: random level, independent deals; full: play from 2 to A
        self.think = think if think in ("fast", "deep", "fused", "rule") else "fast"
        # multipliers only apply to quick games (single deals); the AI plays the same either way
        self.scoring = scoring_name if (length == "quick" and scoring.get(scoring_name)) else "none"
        self.totals = [0, 0]  # accumulated scores per team when a scoring system is used
        self.timeout = max(0, int(timeout))  # 0 = no limit on the turn clock
        self.ai_speed = ai_speed
        self.hint_model = hint_model
        self.record_history = bool(record_history)  # write every round to the server's history
        self.seats = [Seat(i, s["kind"], s.get("model"), s.get("name") or "", s.get("user"),
                           s.get("token")) for i, s in enumerate(seats)]
        for s in self.seats:
            if s.kind == "ai" and not s.name:
                s.name = f"AI {'南东北西'[s.index]}"
        self.spectators: set = set()
        # the connections that asked to see every hand (open cards); the AI never sees more
        # than its own, this only changes what a human is shown
        self.reveal: set = set()
        self.rng = random.Random(seed)
        self.points = [0, 0]  # quick mode: accumulated points per team
        self.deals = 1
        self.game = self.new_game()
        self.status = "waiting"
        self.seq = 0
        self.event_no = 0
        self.event: dict = {"type": "deal", "id": 0}
        self.trick: dict[int, dict] = {}
        # what each player has led and played this round (the card counter shows it)
        self.leads = [0, 0, 0, 0]
        self.kind_counts = [[0] * NUM_KINDS for _ in range(4)]
        self.deadline: float | None = None
        self.turn_started: float | None = None  # when the running human turn began
        self.inbox = [asyncio.Queue() for _ in range(4)]
        self.task: asyncio.Task | None = None
        self.closed = False
        self.created = time.time()
        self.match_no = 1
        self.score = [0, 0]  # matches won per team
        self.round_log: list[dict] = []
        self.review: dict | None = None
        self.paused = False  # play is stopped (see can_run) and goes on from the same spot later
        self.manual_pause: str | None = None  # name of who pressed "暂停", None when not paused by hand
        self.owner = ""  # device id of the browser that opened the table (may manage it like the host)
        self.owner_user = owner_user  # 微信账号（uid）—— 换了设备登录也还能管这张桌
        self.idents: dict = {}  # websocket -> who it is (see app.ident)
        self.last_active = time.time()
        self.pending_redeal = False  # the host asked for a new deal at the same level
        self.pending_replay = False  # the host asked to play a round again
        self.replay_ended = False  # ... the round that just ended (not the running one)
        self.base_totals = [0, 0]   # the score before the running round (a re-deal undoes it)
        self.base_points = [0, 0]
        self.base_score = [0, 0]    # the matches won before the running round
        # what the AI decided and why, per seat (the table shows it when asked)
        self.ai_log: dict[int, list[dict]] = {}
        # the state of the running round, so that it can be played again (复盘)
        self.round_start = None
        self.round_base = ([0, 0], [0, 0], [0, 0])
        # ... and the state of the round that just ended (the result dialog replays that one)
        self.ended_start = None
        self.ended_base = ([0, 0], [0, 0], [0, 0])
        # the round that just ended, as it was when it ended (the result dialog saves it)
        self.ended_game = None
        self.ended_score: dict | None = None
        # ... and what the AI decided in that round (the review shows it)
        self.ended_ai_log: list | None = None
        # the file the server wrote for that round on its own ("记录牌局历史"): a comment
        # the player writes afterwards goes into that file
        self.ended_record_file = ""
        self.playback = False      # 这一局是录像回放（不是自己打的一局 ⇒ 不写新文件）
        self.playback_file = ""   # 录像来自哪个文件（点评写回那个文件，不另写一份）
        # the note that file had before any comment (the automatic one, plus what a player
        # wrote while the round was being played): a comment is put in front of it
        self.ended_record_note = ""
        # who leads the round (the first one to play); needed to put a recorded round back
        self.round_leader = 0
        # the note a player wrote for the running round (it goes into the saved file)
        self.manual_note = ""
        # what the player wrote about the round that just ended (the 点评 button): it goes
        # into the saved file and into the record the review window shows
        self.round_comment = ""
        # a recorded round played back move by move (录像回放), and the record it came from
        self.tape: list[dict] | None = None
        self.tape_i = 0
        self.tape_paused = False   # 录像回放暂停（和「暂停牌桌」是两回事）
        self.tape_shown = 0        # 回放已经放到第几手（决策记录只给到这儿）
        self.tape_gen = 0          # 每跳一次进度 +1（正在放的那一手作废）
        self.tape_done = False     # 录像放完了：桌子停在这儿（不自动发下一局）
        self.tape_names: dict[int, str] = {}   # 录像里的座位名字
        # 录像里每个座位是真人还是 AI（回放时决定「手牌」默认给不给看：
        # 默认真人开着、AI 关着 —— 桌上现在坐的是谁不算数，录像里才是当时的人）
        self.tape_kinds: list[str] = []
        self.replay_rec: dict | None = None
        # 换牌重玩：一位玩家分配这一局的手牌，其他真人玩家要点头同意
        self.swap_owner = -1     # 谁在分配（-1 = 没人）
        self.swap_ask: dict[int, bool] = {}   # 座位 -> 同意了吗
        self.swap_need: list[int] = []        # 要点头的真人座位（AI 不用点头）
        self.swap_ended = False  # 分配的是刚打完的那一局（不是正在打的这一局）
        self.swap_perm: list[int] | None = None  # 分配好的手牌（座位 -> 用谁的手牌）
        self.swap_wait: list[int] | None = None  # 分配好了，等别人点头的那一份
        self.ended_leader = 0    # 刚打完的那一局是谁先出牌
        self.snapshot_round()

    def new_event(self, ev: dict):
        self.event_no += 1
        ev["id"] = self.event_no
        self.event = ev

    def new_game(self):
        if self.length == "full":
            return _core.Game(self.rng.getrandbits(48))
        g = _core.Game(self.rng.getrandbits(48), tribute=False)
        lv = self.rng.randrange(13)
        g.set_levels([lv, lv], self.rng.randrange(2), True)
        return g

    # ------------------------------------------------------------------ seats
    def human_seats(self):
        return [s for s in self.seats if s.kind == "human"]

    def someone_here(self):
        """A table with human players runs while at least one of them is connected; an all-AI
        table runs while someone watches it."""
        humans = self.human_seats()
        if humans:
            return any(s.connected for s in humans)
        return bool(self.spectators)

    def can_manage(self, ident: dict | None) -> bool:
        """The host, or the device that opened this table, may pause / end / close it.

        A table opened by a WeChat account stays manageable by that account, even
        from another phone: the owner is the account, not the browser."""
        if not ident:
            return False
        if ident.get("admin"):
            return True
        if self.owner and ident.get("device") == self.owner:
            return True
        user = ident.get("user") or {}
        return bool(self.owner_user and user.get("uid") == self.owner_user)

    def can_admin(self, ident: dict | None) -> bool:
        """系统管理员（微信登录的那一套）—— 他管的是**整个系统**，不是某一张桌。

        和「房主」的区别：房主是这台机器的主人，只管自己开的桌；系统管理员是
        被指定出来收拾残局的人（删牌局记录、改权限设置、关掉没人管的桌）。"""
        return bool(ident and ident.get("wx_admin"))

    def can_close(self, ident: dict | None) -> bool:
        """谁能**关闭**这张牌桌：房主 / 开桌的人 / 系统管理员。

        为什么单独开一个口子：「玩家都离开了」的牌桌**不会自己消失** —— 人家
        回来还要接着打（这是设计好的，不是漏掉了）。但总有些桌子没人回来了，
        一直占着位子 ⇒ 兜底的办法就是让系统管理员能主动把它关掉。"""
        return self.can_manage(ident) or self.can_admin(ident)

    # ------------------------------------------------------------------ 游客限制
    def guest_restricted(self, ident: dict | None) -> bool:
        """这个连接是不是「受限的游客」—— 没微信登录、还想用辅助功能的。

        限制的是这些：记牌器、出牌统计、重新发牌、重玩这局、明牌。
        理由很直白：**没有身份的人，不看别人的底牌，也不操纵牌局**。

        永远不受限的只有两种人：
        · **登录了微信的**（登录是这套限制的前提）；
        · **房主**（admin：服务器自己，或用房主密码登录的设备）—— 主人不能被
          自己的策略挡在门外。

        ⚠️ **开桌的那台设备不在放行名单里** —— 它也是游客。之前把它豁免了，
        结果「自己开一桌的人」全都看不到限制，功能等于没做。

        只在**公网入口**生效：局域网地址上微信登录根本用不了（回调只能落在
        公网域名），在那里收费没有意义。
        """
        if not perm.load().get("guest_restrict"):
            return False
        if not ident:
            return False      # 不知道是谁就不限（正式的连接一定在 idents 里）
        if ident.get("admin") or ident.get("user"):
            return False
        return bool(ident.get("public"))     # 只有公网入口才限制

    def guest_limited(self, ws) -> bool:
        return self.guest_restricted(self.idents.get(ws))

    def can_run(self):
        """Play goes on unless someone pressed pause or nobody is at the table."""
        if self.manual_pause is not None:
            return False
        if self.tape is not None:
            # 录像回放：有人看着就放（旁观也算，不用真的坐在桌上）
            return self.someone_here() or bool(self.spectators)
        return self.someone_here()

    async def hold(self):
        """Pause while nobody is at the table (play when you like, stop when you leave) or while
        paused by hand; the game goes on from the same spot afterwards."""
        if self.closed or self.can_run():
            return
        self.paused = True
        self.deadline = None
        await self.broadcast()
        while not self.closed and not self.can_run():
            await asyncio.sleep(0.3)
        self.paused = False
        await self.broadcast()
        await asyncio.sleep(0.8)  # let the returning player see the table before play goes on

    async def do_redeal(self):
        """Deal the four hands again at the level of the running round (the same banker, the
        same tribute, the same round number) and put the table back to the start."""
        self.pending_redeal = False
        self.game.redeal()
        self.totals = list(self.base_totals)   # the round that is thrown away does not count
        self.points = list(self.base_points)
        self.trick = {}
        self.reset_play_counts()
        self.ended_record_file = ""   # the round is thrown away, its file with it
        self.ended_record_note = ""
        self.review = None
        self.deadline = None
        self.turn_started = None
        self.tape = None      # the cards are different now, a recording does not fit them
        self.tape_paused = False
        self.tape_done = False
        self.playback = False
        self.snapshot_round()   # the re-dealt cards are the ones a replay must give
        self.ended_start = None  # the round that was thrown away is not replayable any more
        self.new_event({"type": "deal", "redeal": True})
        await self.broadcast()

    def reset_play_counts(self):
        """The card counter describes one round: the leads and the combinations played this
        round start from zero whenever a new round begins."""
        self.leads = [0, 0, 0, 0]
        self.kind_counts = [[0] * NUM_KINDS for _ in range(4)]

    def snapshot_round(self):
        """Remember the state of the running round, so that it can be played again later."""
        self.round_start = self.game.copy()
        self.round_base = (list(self.totals), list(self.points), list(self.score))
        # who leads this round (when the tribute still has to be returned, it is decided
        # when the tribute is over)
        self.round_leader = self.game.current if self.game.phase == PHASE_PLAY else 0
        self.manual_note = ""  # the note of a player belongs to one round only
        self.round_comment = ""
        self.base_score = list(self.score)
        self.ai_log = {}   # the AI's decisions belong to the round they were made in

    @property
    def round_no(self):
        """The number of the round (第 N 局): the number of the recorded round when a
        recording is played back, the engine's otherwise."""
        if self.replay_rec:
            return int(self.replay_rec.get("round_no") or 0)
        return self.game.round_no if self.length == "full" else self.deals

    def remember_ended_round(self):
        """Remember the round that just ended, so that it can be played again later (the
        button in the result dialog)."""
        self.ended_start = self.round_start
        self.ended_base = self.round_base
        self.ended_leader = self.round_leader

    def can_swap(self) -> bool:
        """换牌重玩：重新分配这一局的手牌再打一遍。

        录像回放（磁带）不行 —— 那一局是照着录像放的，不是真的在打。
        从记录摆回牌桌的那一局可以换：记录里有上一局的名次 ⇒ 进贡能按新手牌重做一遍。
        还得有人在桌上 —— 分配手牌是真人做的事。
        """
        if self.tape is not None:
            return False
        if self.status != "playing":
            return False
        return any(s.kind == "human" for s in self.seats)

    async def do_replay(self, ended: bool = False):
        """Put the table back to the start of a round and play it again: the same cards, the
        same level, but the AI thinks again, so that its decisions can be compared.

        `ended` replays the round that just ended (the button in the result dialog); without
        it the round that is being played is replayed."""
        if self.swap_perm is not None:
            # 换牌重玩：按分配好的手牌重打这一局
            perm = self.swap_perm
            self.swap_perm = None
            await self.do_swap_replay(perm, ended)
            return
        self.pending_replay = False
        start, base = (self.ended_start, self.ended_base) if ended else (self.round_start, self.round_base)
        if start is None:
            # no round has ended yet: replay the one that is being played
            start, base = self.round_start, self.round_base
        if start is None:
            return
        self.game = start.copy()
        self.totals = list(base[0])   # the round counts once, not twice
        self.points = list(base[1])
        self.score = list(base[2])
        self.trick = {}
        self.reset_play_counts()
        self.review = None
        self.deadline = None
        self.turn_started = None
        self.tape_done = False   # the recording starts over (it was over)
        if self.tape is None:
            # 重玩这局：AI 重新想，录像里的决策不作数
            # （录像回放时磁带还在 ⇒ 决策记录留着，回放时看的就是它）
            self.ai_log = {}
            self.playback = False
        elif self.replay_rec is not None:
            # 录像回放：重新装一遍录像里的决策（新桌子的 AI 在装载之前已经想过一手，
            # 那是这张桌的，不是录像里的，混在一起会看出错的手）
            self.load_ai_log(self.replay_rec.get("ai_log"))
        self.new_event({"type": "deal", "replay": True})
        await self.broadcast()

    async def do_swap_replay(self, perm: list[int], ended: bool = False):
        """换牌重玩：这一局按**分配好的手牌**再打一遍。

        手牌是「发牌时的那四手」（进贡/还贡动过的那张牌先退回去），
        按分配重新摊给四个位置；然后**进贡/还贡按换过的牌重做一遍**
        （谁进贡、贡什么牌、抗不抗贡都跟着手牌变），出牌顺序按进贡的结果来。
        """
        self.pending_replay = False
        start, base, leader = ((self.ended_start, self.ended_base, self.ended_leader) if ended
                               else (self.round_start, self.round_base, self.round_leader))
        if start is None:
            # no round has ended yet: swap the hands of the round that is being played
            start, base, leader = self.round_start, self.round_base, self.round_leader
        if start is None:
            return
        self.game = start.copy()
        self.game.replay_swapped(list(perm), int(leader))
        self.totals = list(base[0])   # the round counts once, not twice
        self.points = list(base[1])
        self.score = list(base[2])
        self.trick = {}
        self.reset_play_counts()
        self.review = None
        self.deadline = None
        self.turn_started = None
        self.tape = None      # the cards are different now, a recording does not fit them
        self.ai_log = {}      # the AI thinks again
        self.playback = False
        # the hands are different now: the round that is played again is this one
        self.round_start = self.game.copy()
        self.round_base = (list(self.totals), list(self.points), list(self.score))
        # who leads: the one who plays first (the tribute decides it when there is one)
        self.round_leader = self.game.current if self.game.phase == PHASE_PLAY else 0
        self.new_event({"type": "deal", "replay": True, "swap": True})
        await self.broadcast()

    def set_pause(self, on: bool, by: str = ""):
        self.manual_pause = (by or "有人") if on else None

    # ------------------------------------------------------------ 牌局记录
    def score_state(self) -> dict:
        """The score of the table: what it is now, and what it was before the round."""
        return {
            "totals": list(self.totals), "points": list(self.points), "score": list(self.score),
            "base_totals": list(self.base_totals), "base_points": list(self.base_points),
            "base_score": list(self.base_score), "match_no": self.match_no,
        }

    def ended_note(self, rec: dict) -> str:
        """The note of the round that just ended: what the player wrote about it (the
        comment and, before that, the note they wrote while the round was played) and,
        below it, what the server knows about the round (the level and the final ranking).

        The same note is in the file the round was written to, so the review window shows
        the same thing whether it is opened from the result dialog or from the list."""
        parts = []
        if self.round_comment:
            parts.append(self.round_comment)
        if self.manual_note:
            parts.append(self.manual_note)
        parts.append(history.auto_note(rec))
        return "\n".join(parts)

    def save_round_history(self) -> str | None:
        """Write the round that just ended to the server's history folder (the automatic
        "记录牌局历史"). The note says which level was played and the final ranking; a note
        a player wrote for this round is kept above it. A failure never breaks the game."""
        try:
            rec = history.build_record(self, include_history=True, source="auto")
            note = self.ended_note(rec)
            rec["note"] = note
            name, _ = history.write_record(rec, source="auto")
            self.ended_record_file = name    # a comment on this round goes into this file
            self.ended_record_note = note
            return name
        except Exception:
            traceback.print_exc()
            return None

    def comment_round(self, note: str) -> tuple[str, str, bool]:
        """Put the player's comment on the round that just ended into the record file.

        The file the server wrote by itself for this round is the one that gets the
        comment (the same "说明 / 备注" field the "保存对局" button fills in). A table
        that does not record the history automatically gets the file written now, so a
        comment is never lost.

        Returns (file name, full path, whether an existing file was updated)."""
        note = str(note or "").strip()[:2000]
        if self.ended_game is None:
            raise ValueError("还没有打完的一局牌")
        self.round_comment = note
        if self.ended_record_file:
            try:
                rec = history.read_record(self.ended_record_file)
                # the comment goes in front of the note the file already had (the automatic
                # one, and what a player wrote while the round was played)
                base = self.ended_record_note or history.auto_note(rec)
                rec["note"] = f"{note}\n{base}".strip() if note else base
                path = history.rewrite_record(self.ended_record_file, rec)
                return self.ended_record_file, path, True
            except Exception:
                traceback.print_exc()
        # no file of its own for this round: write it now, with the comment in it
        rec = history.build_record(self, include_history=True, source="manual",
                                   game=self.ended_game, score=self.ended_score,
                                   ai_log=self.ended_ai_log)
        base = history.auto_note(rec)
        if self.manual_note:
            base = f"{self.manual_note}\n{base}"
        rec["note"] = f"{note}\n{base}".strip()
        name, path = history.write_record(rec, source="manual")
        self.ended_record_file = name
        self.ended_record_note = base
        return name, path, False

    def note_round(self, i: int, text: str, by: str = "") -> tuple[str, str]:
        """A note on one move of the round that just ended (the 复盘 window writes them
        there). It goes into the record file of that round: the file the server wrote for
        it, or one written now when the table does not record the history automatically
        (a note is never lost).

        Returns (file name, full path)."""
        if self.ended_game is None:
            raise ValueError("还没有打完的一局牌")
        i = int(i)
        rec = None
        if self.ended_record_file:
            try:
                rec = history.read_record(self.ended_record_file)
            except Exception:
                rec = None
        if rec is None:
            rec = history.build_record(self, include_history=True, source="manual",
                                       game=self.ended_game, score=self.ended_score,
                                       ai_log=self.ended_ai_log or [])
            rec["note"] = self.ended_note(rec)
            name, _ = history.write_record(rec, source="manual")
            self.ended_record_file = name
            self.ended_record_note = rec["note"]
            rec = history.read_record(name)
        moves = rec.get("moves") or []
        if not (0 <= i < len(moves)):
            raise ValueError("这一步不在这一局里")
        history.set_note(rec, i, text, by=by)
        path = history.rewrite_record(self.ended_record_file, rec)
        return self.ended_record_file, path

    def save_round(self, note: str = "", include_history: bool = True,
                   ended: bool = False) -> tuple[str, str]:
        """Save a round as a file on the server (the "保存对局" button).

        `ended` saves the round that just ended (the button in the result dialog), even
        when the table has already moved on to the next one."""
        game = self.ended_game if (ended and self.ended_game is not None) else None
        score = self.ended_score if (ended and self.ended_score is not None) else None
        rec = history.build_record(self, note=note, include_history=include_history,
                                   source="manual", game=game, score=score,
                                   ai_log=self.ended_ai_log if ended else None)
        name, path = history.write_record(rec, source="manual")
        if note and not ended:
            self.manual_note = note   # the automatic record of this round keeps it too
        return name, path

    def ended_record(self) -> dict:
        """The record of the round that just ended (the "复盘" button in the result dialog):
        the four hands at the start, every move of the round and the result.

        The round is not written to a file here: the button only looks at it."""
        if self.ended_game is None and self.replay_rec is not None:
            # 录像回放：这一局就是录像里放的那一局 ⇒ 看的是它自己的那份记录
            # （点评写回它来的那个文件）
            rec = dict(self.replay_rec)
            if self.playback_file:
                rec["file"] = self.playback_file
            return rec
        if self.ended_game is None:
            raise ValueError("还没有打完的一局牌")
        rec = history.build_record(self, include_history=True, source="review",
                                   game=self.ended_game, score=self.ended_score,
                                   ai_log=self.ended_ai_log)
        rec["note"] = self.ended_note(rec)
        return rec

    def load_record(self, rec: dict, replay: bool = False, perm: list[int] | None = None):
        """Put a recorded round on the table: the same hands and the same level, played
        back move by move (录像回放).

        The round goes back to where it started: **before the tribute** (进贡/还贡) — the
        returns are played again from there, so a replay starts with the tribute, the way
        the round was played.

        `replay` plays the round again instead of playing the recording back: the tape
        stays empty, so the table plays the round itself and the AI thinks again (the
        hands, the level and everything else come from the record).

        `perm` hands the round's hands around: `perm[p]` is the seat whose hand seat `p`
        gets. The tribute is done again with the new hands (the record has the finishing
        order of the previous round, so it can be)."""
        g = history.rebuild_round(rec)
        leader = int(rec.get("leader", 0) or 0)
        if perm and sorted(int(x) for x in perm) == [0, 1, 2, 3] and list(perm) != [0, 1, 2, 3]:
            # 换牌：把这一局的手牌重新分一遍，进贡/还贡按新手牌重做一遍
            g.replay_swapped([int(x) for x in perm], leader)
        self.totals = list(rec.get("base_totals") or self.totals)
        self.points = list(rec.get("base_points") or self.points)
        self.score = list(rec.get("base_score") or self.score)
        self.base_totals = list(self.totals)
        self.base_points = list(self.points)
        self.base_score = list(self.score)
        self.round_base = (list(self.totals), list(self.points), list(self.score))
        self.round_start = g            # the "重玩这局" button plays these hands again
        self.round_leader = leader
        self.manual_note = str(rec.get("note") or "")
        # 录像回放：还贡的那几手排在出牌的前面 ⇒ 回放从进贡/还贡开始
        self.tape = None if replay else (history.return_moves(rec) + list(rec.get("moves") or []))
        self.tape_i = 0
        self.tape_paused = False
        self.tape_shown = 0
        self.tape_gen = 0
        self.tape_done = False
        # 回放不是自己打的一局：打完了**不写新的记录文件**（那一局已经有一份记录了）
        self.playback = not replay
        self.playback_file = str(rec.get("file") or "")
        # 记录里 AI 当时的决策：回放时点 AI 头像旁的按钮就能看它为什么那么出
        self.load_ai_log([] if replay else rec.get("ai_log"))
        # 录像里的座位名字：回放时桌上是现在这张桌的人名，决策记录里要写录像里的那个
        self.tape_names = {}
        # 录像里每个座位是真人还是 AI（回放时「手牌」默认给不给看：真人开着、AI 关着）。
        # 老记录没有座位信息 ⇒ 不知道 ⇒ 客户端按「开着」处理（别把牌藏起来）。
        self.tape_kinds = []
        for st in (rec.get("seats") or []):
            try:
                i = int(st.get("seat"))
            except (TypeError, ValueError):
                continue
            self.tape_names[i] = str(st.get("name") or "")
            if 0 <= i < 4:
                while len(self.tape_kinds) <= i:
                    self.tape_kinds.append("")
                self.tape_kinds[i] = str(st.get("kind") or "human")
        self.replay_rec = rec
        if rec.get("match_no"):
            self.match_no = int(rec["match_no"])
        # the running loop takes the new round up, the same way as the "复盘重玩" button
        self.pending_replay = True
        self.replay_ended = False

    def load_ai_log(self, entries):
        """把一份记录里的 AI 决策装进来（按座位分开）。

        回放的时候用它：桌上的「AI 决策记录」按钮看的就是这份记录里的决策，
        不是这一局重新想的（回放时 AI 根本不用想）。"""
        self.ai_log = {}
        for e in entries or []:
            self.ai_log.setdefault(int(e.get("seat", 0)), []).append(dict(e))
        for seat in self.ai_log:
            self.ai_log[seat].sort(key=lambda x: int(x.get("i", 0)))

    def tape_ai_seats(self):
        """录像里哪几个座位有 AI 的决策记录（回放时前端据此给出按钮）。"""
        if self.tape is None:
            return []
        return sorted(self.ai_log.keys())

    async def wait_tape(self):
        """等一会儿再放下一手（录像回放）。

        暂停时**冻住**这个计时：继续之后接着走完剩下的一半，不是重新计时。"""
        left = TAPE_DELAY
        while left > 0 and not self.closed:
            if self.tape_paused:
                await asyncio.sleep(0.2)
                continue
            step = min(0.2, left)
            await asyncio.sleep(step)
            left -= step

    async def wait_tape_done(self):
        """录像放完了：等在这儿，别自动发下一局。

        客户端这时候给「回放完成」那一屏（关掉它就回首页）。
        换一段录像（`tape_gen` 变了）、重新发牌、重玩这局 ⇒ 接着走。"""
        gen = self.tape_gen
        while not self.closed:
            if self.pending_redeal or self.pending_replay or self.tape_gen != gen:
                return
            await asyncio.sleep(0.3)

    def tape_finished(self) -> bool:
        """录像放完了吗？放完了 ⇒ 桌子停在这儿（**不自动发下一局**）。"""
        return self.tape is not None and self.tape_i >= len(self.tape)

    async def finish_tape(self):
        """录像放完了：告诉客户端一声（它给「回放完成」那一屏），然后停在这儿。

        **不发下一局** —— 用户在那一屏上关掉它就回首页。"""
        self.tape_done = True
        await self.broadcast()
        await self.wait_tape_done()

    def next_tape_move(self, p: int):
        """The next move of the recording (录像回放). None when the recording is over."""
        if self.tape is None:
            return None
        while self.tape_i < len(self.tape):
            m = self.tape[self.tape_i]
            self.tape_i += 1
            if int(m.get("seat", -1)) != p:
                # the recording and the table disagree: stop instead of playing a wrong card
                self.tape = None
                return None
            return (int(m.get("kind", 0)), int(m.get("key", 0)),
                    [int(c) for c in (m.get("cards") or [])])
        # 放完了：磁带**留着**（客户端还要知道这是回放：它给「回放完成」那一屏），
        # 只是没有下一手了 ⇒ 桌子停在这儿，不自动发下一局。
        return None

    def seek_tape(self, to: int) -> bool:
        """把录像回放跳到第 to 手（进度条）。

        引擎的状态是**重摆**出来的：录像回放本来就是「把这一局摆回牌桌再放一遍」，
        跳进度不过是把它摆到别的地方 —— 从这一局的起点重摆，把前 to 手再走一遍。

        摆的时候顺手把这一墩的出牌、每家领出几次、出了哪些牌型都算出来，
        这样跳过去之后桌上的样子和一步步放过去的一样。"""
        if self.tape is None or self.replay_rec is None:
            return False
        try:
            to = max(0, min(int(to), len(self.tape)))
        except (TypeError, ValueError):
            return False
        try:
            g = history.rebuild_round(self.replay_rec)
        except Exception:
            return False
        trick: dict[int, dict] = {}
        leads = [0, 0, 0, 0]
        kind_counts = [[0] * NUM_KINDS for _ in range(4)]
        ev: dict = {"type": "seek"}
        for m in self.tape[:to]:
            seat = int(m.get("seat", -1))
            kind = int(m.get("kind", 0))
            key = int(m.get("key", 0))
            cards = [int(c) for c in (m.get("cards") or [])]
            before_trick = g.trick_id
            phase_before = g.phase
            try:
                g.apply(kind, key, cards)
            except Exception:
                return False
            if phase_before == PHASE_RETURN:
                # 还贡不是出牌：桌面上不出牌区，只记一笔
                ev = {"type": "return", "from": seat, "card": cards[0] if cards else 0}
                if g.phase == PHASE_PLAY:
                    trick = {}
                continue
            info = {"kind": kind, "key": key, "cards": cards,
                    "desc": g.describe(kind, key, cards) if kind != KIND_PASS else "过"}
            if kind != KIND_PASS and not trick:
                leads[seat] += 1
            if kind != KIND_PASS and kind < NUM_KINDS:
                kind_counts[seat][kind] += 1
            trick[seat] = dict(info, pass_=kind == KIND_PASS)
            ev = dict(info, type="pass" if kind == KIND_PASS else "play", player=seat, how="tape")
            if g.trick_id != before_trick:
                ev["trick_end"] = True
                ev["leader"] = g.current
                trick = {}
        self.game = g
        self.trick = trick
        self.leads = leads
        self.kind_counts = kind_counts
        self.tape_i = to
        self.tape_shown = to
        self.tape_gen += 1     # 正在放的那一手作废（它已经算过 tape_i 了）
        self.tape_done = False  # 跳回去了 ⇒ 录像还没放完
        self.deadline = None
        self.turn_started = None
        self.review = None
        # 跳回去了 ⇒ 这一局还没打完 ⇒ 还是回放（别写新的记录文件）
        self.playback = True
        self.ended_record_file = ""
        self.new_event(ev)
        return True

    def tape_steps(self) -> list[dict]:
        """录像的每一手（进度条上标出来：谁出的、出了什么）。"""
        out = []
        for i, m in enumerate(self.tape or []):
            kind = int(m.get("kind", 0))
            cards = [int(c) for c in (m.get("cards") or [])]
            out.append({
                "i": i,
                "seat": int(m.get("seat", -1)),
                "kind": kind,
                "key": int(m.get("key", 0)),
                "cards": cards,
                "desc": str(m.get("desc") or ("过" if kind == KIND_PASS else "")),
                "pass": bool(m.get("pass")) or kind == KIND_PASS,
            })
        return out

    def join(self, seat_index: int | None, name: str, token: str | None = None, user: str | None = None):
        """Take a seat.

        `token` is the seat token the browser already has; `user` is the WeChat
        account (uid) sitting down. A player who logs in again finds the seat
        they had before, even from another phone: the seat token of a logged-in
        player is computed from the account, not drawn at random."""
        if token:
            for s in self.seats:
                if s.token == token:
                    if name:
                        s.name = name
                    return s.index, token
        if user:
            for s in self.seats:
                if s.user == user:
                    if name:
                        s.name = name
                    if not s.token:      # 兜底：登记表的记录不完整时重算一个
                        s.token = accounts.seat_token(user, self.id, s.index)
                    return s.index, s.token
        if seat_index is None:
            free = [s for s in self.seats if s.kind == "human" and not s.taken]
            if not free:
                raise ValueError("没有空余的玩家座位")
            seat_index = free[0].index
        s = self.seats[seat_index]
        if s.kind != "human":
            raise ValueError("该座位是 AI")
        if s.taken:
            raise ValueError("该座位已有人")
        s.token = accounts.seat_token(user, self.id, s.index) if user else secrets.token_urlsafe(12)
        s.user = user
        s.name = name or f"玩家{seat_index + 1}"
        return seat_index, s.token

    def seat_of_token(self, token):
        for s in self.seats:
            if s.token and s.token == token:
                return s.index
        return None

    def summary(self):
        """What the table list shows: progress, who is playing, paused or not."""
        g = self.game
        info = self.public_info()
        info.update({
            "created": self.created,
            "last_active": self.last_active,
            "paused": self.paused or self.manual_pause is not None,
            "pause_by": self.manual_pause,
            "level": g.level,
            "team_level": list(g.team_level),
            "round_no": self.round_no,
            "match_no": self.match_no,
            "score": self.score,
            "points": self.points,
            "humans": sum(1 for s in self.seats if s.kind == "human"),
            "connected": sum(1 for s in self.seats if s.kind == "human" and s.connected),
            "spectators": len(self.spectators),
        })
        return info

    def public_info(self):
        return {
            "id": self.id,
            "mode": self.mode,
            "length": self.length,
            "think": self.think,
            "scoring": self.scoring,
            "status": self.status,
            "timeout": self.timeout,
            "unlimited": self.timeout <= 0,
            "seats": [{"index": s.index, "kind": s.kind, "name": s.name, "taken": s.taken,
                       "connected": s.connected,
                       "model": s.model.split("/")[-1].split("\\")[-1] if s.model else None}
                      for s in self.seats],
        }

    def fill_ai(self):
        for s in self.seats:
            if s.kind == "human" and not s.taken:
                s.kind = "ai"
                s.model = self.hint_model
                s.name = f"AI {'南东北西'[s.index]}"

    def maybe_start(self):
        if self.status == "waiting" and all(s.taken and s.connected for s in self.human_seats()):
            self.status = "playing"
            self.new_event({"type": "deal"})
            self.task = asyncio.get_running_loop().create_task(self.loop())
            return True
        return False

    def close(self):
        self.closed = True
        if self.task:
            self.task.cancel()

    async def end(self, message: str):
        """Close the table for good and send everybody at it back to the home page."""
        conns = [w for s in self.seats for w in s.connections] + list(self.spectators)
        self.close()
        await asyncio.gather(*(self.send(w, {"type": "closed", "message": message}) for w in conns))

    # ------------------------------------------------------------------ views
    def move_info(self, kind, key, cards):
        cards = list(cards)
        return {"kind": kind, "key": key, "cards": cards,
                "desc": self.game.describe(kind, key, cards) if kind != KIND_PASS else "过"}

    def tribute_leader(self, g) -> int:
        """Who leads the round after the tribute: the player that paid the first tribute card
        (the bigger one of the two when both of them pay). When the tribute was resisted
        nobody pays, and the first-place finisher of the round before leads (-1 when the
        table does not know)."""
        for (a, _b, _c, is_return) in g.tribute():
            if not is_return:
                return int(a)
        if g.anti_tribute:
            return int(self.round_leader)
        return -1

    def tribute_jokers(self, g) -> list:
        """The big jokers of the round when the tribute was resisted: who holds them and how
        many. Only then: the cards of a round are nobody's business until they are played."""
        if not g.anti_tribute:
            return []
        out = []
        for p in range(4):
            n = sum(1 for c in g.dealt(p) if c == BIG_JOKER)
            if n:
                out.append({"seat": p, "count": n})
        return out

    def view(self, v: int, all_hands: bool = False, limited: bool = False):
        """The state one viewer gets. `all_hands` is that viewer's open-cards mode: it shows
        every hand on the table. It says nothing about the AI, which still only ever sees its
        own cards (the engine encodes the hand of the player to move).

        `limited` is a guest who may not use the helper features: they get neither the
        other players' hands nor the data behind the card counter and the play stats —
        those are simply not sent, so there is nothing to work out from the traffic."""
        g = self.game
        counts = list(g.hand_counts())
        finished = list(g.finished)
        st = {
            "type": "state",
            "seq": self.seq,
            "room": self.id,
            "mode": self.mode,
            "length": self.length,
            "points": self.points,
            "think": self.think,
            "scoring": self.scoring,
            "totals": self.totals,
            "status": self.status,
            "you": v,
            "phase": g.phase,
            "current": g.current,
            "level": g.level,
            "wild": g.wild,
            "team_level": list(g.team_level),
            "banker": g.banker,
            "round_no": self.round_no,
            "match_no": self.match_no,
            "score": self.score,
            "a_fail": list(g.a_fail),
            "is_leading": g.is_leading,
            "counts": counts,
            "finished": finished,
            "seats": [{"name": s.name, "kind": s.kind, "connected": s.connected or s.kind == "ai",
                       "taken": s.taken or s.kind == "ai",
                       "ready": s.ready or s.kind == "ai"} for s in self.seats],
            "paused": self.paused,
            "pause_by": self.manual_pause,
            "trick": {str(k): val for k, val in self.trick.items()},
            "tribute": [{"from": a, "to": b, "card": c, "is_return": r} for (a, b, c, r) in g.tribute()],
            "pending_returns": [list(x) for x in g.pending_returns()],
            "anti_tribute": g.anti_tribute,
            # who leads after the tribute, and the big jokers when the tribute was resisted
            "tribute_leader": self.tribute_leader(g),
            "tribute_jokers": self.tribute_jokers(g),
            "deadline": int(self.deadline * 1000) if self.deadline else None,
            "server_time": int(time.time() * 1000),
            "timeout": self.timeout,
            "unlimited": self.timeout <= 0,
            "warn_at": TIMEOUT_WARN_AT,
            "event": self.event,
            "hands": {},
            "revealed": bool(all_hands),
            "hint_available": bool(self.hint_model),
            "tape": self.tape is not None,   # a recording is played back
            "tape_paused": self.tape_paused,   # the playback is paused
            "tape_ai": self.tape_ai_seats(),   # the seats whose decisions the recording has
            "tape_kinds": list(self.tape_kinds),   # 录像里每个座位是真人还是 AI
            "tape_names": {str(k): v for k, v in self.tape_names.items()},   # 录像里的座位名字
            "tape_shown": self.tape_shown,   # how many moves the playback has played
            "tape_total": len(self.tape) if self.tape is not None else 0,   # how many it has
            "tape_pos": self.tape_shown,   # where the playback is (the progress bar)
            "tape_done": self.tape_done,   # the recording is over: the table stays as it is
            "can_swap": self.can_swap(),   # 换牌重玩：重新分配这一局的手牌再打一遍
        }
        lm = g.last_move()
        st["last_move"] = dict(self.move_info(*lm), player=g.last_player) if lm else None
        if v >= 0:
            st["hand"] = list(g.hand(v))
        st["limited"] = bool(limited)
        # 录像回放：磁带在放的时候，四家的手牌都发下去（**连受限的游客也给**）——
        # 回放就是拿来复盘的，把牌藏起来没道理；也不涉及公平性：回放时桌上的人
        # 不参与思考，磁带照放。
        playback = self.tape is not None
        if limited and not playback:
            # 受限的游客：记牌器和出牌统计的数据根本不下发，手牌也不给
            # （回放时除外：手牌、记牌器、出牌统计都给，见下面）
            pass
        else:
            # cards played this round by each player (public; used by the card counter)
            st["played"] = [list(g.played(p)) for p in range(4)]
            # how many times each player led this round, and how many combinations of each kind
            # they played (the card counter shows both)
            st["leads"] = list(self.leads)
            st["kind_counts"] = [list(self.kind_counts[p]) for p in range(4)]
        if playback:
            # 录像回放：这一局**摆回牌桌时**的那四手（前端按它理牌，
            # 再把打出去的牌从原来那一列里去掉 ⇒ 剩下的牌和出牌历史对得上，
            # 也看得出这个人当时是怎么打算的）
            st["tape_hands"] = [list(g.dealt(p)) for p in range(4)]
        visible = set()
        if playback or (not limited and (all_hands or (v < 0 and not self.human_seats()) or self.mode == "teach")):
            visible = {0, 1, 2, 3}
        elif v in finished:
            visible = {(v + 2) % 4}
        for p in visible:
            if p != v:
                st["hands"][str(p)] = list(g.hand(p))
        sc = scoring.get(self.scoring)
        st["bombs"] = list(g.bombs)
        st["multiplier"] = g.multiplier(sc["doubles"], sc["cap"]) if sc else 1
        if g.phase in (PHASE_ROUND_OVER, PHASE_MATCH_OVER):
            r = g.last_result()
            if r:
                order, win_team, gain, match_over, before, after, a_reset = r
                if self.length == "quick":  # every quick deal stands alone: no "过 A", no match to win
                    match_over, a_reset = False, False
                st["result"] = {"order": list(order), "win_team": win_team, "gain": gain,
                                "match_over": match_over, "before": list(before), "after": list(after),
                                "a_reset": a_reset,
                                "score": int(g.round_score(win_team, sc["doubles"], sc["cap"])) if sc else None}
        if self.review and v == self.review.get("seat"):
            st["review"] = self.review
        return st

    async def send(self, ws, msg):
        try:
            await ws.send_json(msg)
        except Exception:
            pass

    async def notify(self, msg: dict):
        """A short message to everybody at the table (not a full state): warnings and the like."""
        jobs = []
        for s in self.seats:
            for ws in list(s.connections):
                jobs.append(self.send(ws, msg))
        for ws in list(self.spectators):
            jobs.append(self.send(ws, msg))
        if jobs:
            await asyncio.gather(*jobs)

    async def send_seat(self, seat: int, msg: dict):
        """A message to one seat only (every device that sits there)."""
        if seat < 0 or seat > 3:
            return
        jobs = [self.send(ws, msg) for ws in list(self.seats[seat].connections)]
        if jobs:
            await asyncio.gather(*jobs)

    async def broadcast(self):
        self.seq += 1
        jobs = []
        # 每种视图算一次就够：座位 + 要不要全牌 + 是不是受限的游客
        # （同一个座位上的两台设备可能一个登录了一个没登录，所以这个也得算进去）
        cache: dict = {}

        def msg_for(v: int, ws):
            lim = self.guest_limited(ws)
            key = (v, ws in self.reveal, lim)
            m = cache.get(key)
            if m is None:
                m = self.view(v, ws in self.reveal, limited=lim)
                cache[key] = m
            return m

        for s in self.seats:
            for ws in list(s.connections):
                jobs.append(self.send(ws, msg_for(s.index, ws)))
        for ws in list(self.spectators):
            jobs.append(self.send(ws, msg_for(-1, ws)))
        if jobs:
            await asyncio.gather(*jobs)

    # ------------------------------------------------------------------ actions
    def _apply(self, p, mv, how="normal"):
        self.last_active = time.time()
        g = self.game
        kind, key, cards = mv[0], mv[1], list(mv[2])
        before_trick = g.trick_id
        phase_before = g.phase
        g.apply(kind, key, cards)
        if phase_before == PHASE_RETURN:
            self.new_event({"type": "return", "from": p, "to": [t for t in g.tribute() if t[3]][-1][1],
                            "card": cards[0], "how": how})
            if g.phase == PHASE_PLAY:
                self.trick = {}
            return
        info = self.move_info(kind, key, cards)
        # the first play of a trick is the lead: the player who makes it leads the next one.
        # That is how a player comes by the lead — the random one at the start of a round,
        # the one the tribute gives, the one won in a trick and the one after a 接风.
        if kind != KIND_PASS and not self.trick:
            self.leads[p] += 1
        if kind != KIND_PASS and kind < NUM_KINDS:
            self.kind_counts[p][kind] += 1
        self.trick[p] = dict(info, pass_=kind == KIND_PASS)
        self.new_event(dict(info, type="pass" if kind == KIND_PASS else "play", player=p, how=how,
                            bomb=kind in BOMB_KINDS, finished=p in g.finished and kind != KIND_PASS))
        if g.phase in (PHASE_ROUND_OVER, PHASE_MATCH_OVER):
            r = g.last_result()
            self.event["round_over"] = True
            sc = scoring.get(self.scoring)
            if r and sc:
                v = int(g.round_score(r[1], sc["doubles"], sc["cap"]))
                self.totals[r[1]] += v
                self.totals[1 - r[1]] -= v
            if r and self.length == "quick":
                gain = int(g.round_score(r[1], sc["doubles"], sc["cap"])) if sc else r[2]
                self.points[r[1]] += gain
                self.points[1 - r[1]] -= gain
            elif r and r[3]:
                self.score[r[1]] += 1
            if r:
                self.round_log.append({"round": g.round_no, "order": list(r[0]), "win_team": r[1],
                                       "gain": r[2], "after": list(r[5])})
            # the round that just ended: the result dialog can still save it
            self.ended_game = g.copy()
            self.ended_score = self.score_state()
            self.ended_ai_log = self.ai_log_entries()
            if self.playback:
                # 录像回放：这一局已经有一份记录了，别再写一份重复的
                # 点评和逐步点评写回**原来那个文件**（没有就从这一局现写一份）
                self.ended_record_file = self.playback_file
                self.playback = False
            elif self.record_history:
                self.save_round_history()   # 记录牌局历史: every round is written to the server
        elif g.trick_id != before_trick:
            self.event["trick_end"] = True
            self.event["jiefeng"] = g.jiefeng
            self.event["leader"] = g.current
            self.trick = {}

    def ai_move(self, p):
        """The AI's move and the reason for it. Runs in a worker thread, so it must not touch
        the room: the reason is recorded by the caller."""
        seat = self.seats[p]
        g = self.game.copy()
        try:
            agent = get_agent(seat.model, self.think)
            return agent.choose_with_info(g)
        except Exception:
            traceback.print_exc()
            moves = g.legal_moves()
            return moves[g.rule_choice()], {"source": "net", "reason": {"code": "forced"}, "alts": []}

    def ai_log_entries(self) -> list:
        """Every AI decision of the running round, in the order the moves were played.

        The log is kept per seat (the table asks for one seat at a time); the record of
        the round wants them all, in the order of the moves."""
        out = []
        for seat in sorted(self.ai_log):
            out.extend(self.ai_log[seat])
        out.sort(key=lambda e: e.get("i", 0))
        return out

    def record_decision(self, p, mv, info):
        """Keep what the AI decided and why, so that the table can show it when asked.

        The entry also knows **which move of the round it is** (`i`): the decision is
        recorded before the move is played, so the number of moves so far is exactly the
        index the move gets in the record of the round (see history.build_record)."""
        kind, key, cards = mv[0], mv[1], list(mv[2])
        alts = []
        for a in ((info or {}).get("alts") or []):
            alt = dict(a)
            alt["desc"] = self.move_info(a.get("kind", 0), a.get("key", 0), a.get("cards") or [])["desc"]
            alts.append(alt)
        reason = (info or {}).get("reason") or {"code": (info or {}).get("source", "net")}
        source = (info or {}).get("source", "net")
        why = (info or {}).get("why")
        entry = {
            "i": len(self.game.history()),
            # 第几轮（墩）：决策的时候这一轮还没结束，所以引擎的轮号就是这一手所属的轮
            "trick": int(self.game.trick_id) + 1,
            "seat": p,
            "move": dict(self.move_info(kind, key, cards)),
            "reason": reason,
            "source": source,
            "why": why,
            "text": explain.explain(why, reason, source, alts),
            "alts": alts,
            "round": self.game.round_no,
        }
        log = self.ai_log.setdefault(p, [])
        log.append(entry)
        del log[:-40]  # only the last decisions of a seat are kept

    def sys_move(self, g):
        """The system's own move when a human's clock ran out: pass, or the smallest legal play
        when the player has to lead (the engine sorts the legal moves, so the first one is the
        smallest). The AI is never asked to play for a human."""
        moves = g.legal_moves()
        if not moves:
            return None
        kind = moves[0][0]
        if kind == KIND_PASS:
            return moves[0], "sys_pass"
        if kind == KIND_TRIBUTE:
            return moves[0], "sys_return"
        return moves[0], "sys_min"

    def set_timeout(self, seconds: int):
        """The turn clock of the room: 0 = no limit. A running turn keeps its start time, so a
        shorter limit takes effect at once and a longer one gives the player the new time."""
        self.timeout = 0 if seconds <= 0 else max(TIMEOUT_MIN, min(TIMEOUT_MAX, int(seconds)))
        if self.timeout <= 0:
            self.deadline = None
        elif self.turn_started is not None:
            self.deadline = self.turn_started + self.timeout

    def hints(self, k=5):
        g = self.game.copy()
        agent = get_agent(self.hint_model, self.think)
        ev = agent.evaluate(g)
        out = []
        for (kind, key, cards), q in ev[:k]:
            out.append(dict(self.move_info(kind, key, cards), q=round(q * 3, 3)))
        return out

    async def wait_human(self, p):
        g = self.game
        q = self.inbox[p]
        while True:
            msg, ws = await q.get()
            act = msg.get("action")
            err = None
            mv = None
            if g.phase == PHASE_RETURN:
                if act == "return":
                    c = msg.get("card")
                    for m in g.legal_moves():
                        if list(m[2]) == [c]:
                            mv = m
                    if mv is None:
                        err = "还贡牌必须是 10 或以下的牌"
                else:
                    err = "请先选择一张牌还贡"
            elif act == "pass":
                if g.is_leading:
                    err = "你是首家，必须出牌"
                else:
                    mv = (KIND_PASS, 0, [])
            elif act == "play":
                cards = [int(c) for c in msg.get("cards", [])]
                interps = [tuple(x) for x in g.legal_interpretations(cards)]
                if msg.get("kind") is not None:
                    interps = [x for x in interps if x[0] == msg["kind"] and x[1] == msg.get("key", x[1])]
                if not interps:
                    err = "管不上上家的牌" if _core.classify_cards(cards, g.level) else "不是有效牌型"
                else:
                    kinds = sorted({x[0] for x in interps})
                    if len(kinds) > 1:
                        opts = []
                        for kd in kinds:
                            best = max((x for x in interps if x[0] == kd), key=lambda x: x[1])
                            opts.append(self.move_info(best[0], best[1], best[2]))
                        await self.send(ws, {"type": "choose", "options": opts})
                        continue
                    mv = max(interps, key=lambda x: x[1])
            else:
                continue
            if err:
                await self.send(ws, {"type": "error", "message": err})
                continue
            return mv

    def ready_limit(self) -> float:
        """How long the players may take to press "ready" for the next round: the room's turn
        clock, or no limit at all."""
        return float(self.timeout) if self.timeout > 0 else 1e9

    async def wait_continue(self):
        for s in self.seats:
            s.ready = s.kind == "ai"
        await self.broadcast()
        gen = self.tape_gen      # 跳了回放进度就别再等了
        humans = self.human_seats()
        if not humans:
            # nobody has to press "ready": wait a moment, but a re-deal or a replay cuts it short
            end = time.time() + 5
            while time.time() < end and not (self.pending_redeal or self.pending_replay) \
                    and self.tape_gen == gen:
                await asyncio.sleep(0.2)
            if self.tape_gen != gen:
                return
            await self.hold()
            return
        t_end = time.time() + self.ready_limit()
        while not self.closed:
            if self.pending_redeal or self.pending_replay:
                return
            if self.tape_gen != gen:
                return
            if not self.can_run():
                await self.hold()
                t_end = time.time() + self.ready_limit()
            # players who left do not hold up the others
            if all(s.ready or not s.connected for s in humans):
                return
            if time.time() > t_end:
                return
            await asyncio.sleep(0.2)

    def ai_delay(self):
        base = 0.55 if self.mode == "teach" else 0.85
        return (base + random.random() * 0.5) / max(0.2, self.ai_speed)

    async def ai_turn(self, p):
        """The AI's move. The search must not keep the table waiting forever: when it does not
        finish within AI_THINK_LIMIT seconds the network's quick (no-search) move is played."""
        seat = self.seats[p]
        g = self.game.copy()
        try:
            fallback, finfo = get_agent(seat.model, self.think).choose_with_info(g, quick=True)
        except Exception:
            traceback.print_exc()
            moves = g.legal_moves()
            fallback = moves[0] if moves else None
            finfo = {"source": "net", "reason": {"code": "forced"}, "alts": []}
        loop = asyncio.get_running_loop()
        fut = loop.run_in_executor(_ai_executor, self.ai_move, p)
        done, _ = await asyncio.wait({fut}, timeout=AI_THINK_LIMIT)
        if done:
            mv, info = fut.result()
            self.record_decision(p, mv, info)
            return mv
        # the Rust search cannot be interrupted: the thread runs to the end on its own, but the
        # table does not wait for it
        fut.cancel()
        await self.notify({"type": "ai_timeout", "player": p, "limit": int(AI_THINK_LIMIT)})
        if fallback is not None:
            self.record_decision(p, fallback, dict(finfo, reason={"code": "timeout"}))
        return fallback

    async def loop(self):
        loop = asyncio.get_event_loop()
        g = self.game
        try:
            await self.broadcast()
            await asyncio.sleep(1.2)
            if g.phase == PHASE_RETURN or g.tribute():
                self.new_event({"type": "tribute"})
                await self.broadcast()
                await asyncio.sleep(1.0)
            while not self.closed:
                g = self.game      # the game may have been replaced (跳进度 / 换牌重玩)
                if self.pending_replay:
                    await self.do_replay(self.replay_ended)
                    g = self.game
                    continue
                if self.pending_redeal:
                    await self.do_redeal()
                    continue
                if g.phase in (PHASE_ROUND_OVER, PHASE_MATCH_OVER):
                    self.deadline = None
                    if self.tape is not None:
                        # 录像放完了：桌子就停在这儿（客户端给「回放完成」那一屏）——
                        # **不自动发下一局**，也不重开一局。
                        await self.finish_tape()
                        continue
                    self.remember_ended_round()   # this round can be played again
                    gen = self.tape_gen
                    await self.wait_continue()
                    if self.closed:
                        break
                    if self.tape_gen != gen:
                        continue   # the playback was jumped: go on playing the recording
                    if self.pending_replay:
                        # the round is played again instead of the next one
                        await self.do_replay(self.replay_ended)
                        g = self.game
                        continue
                    if self.length == "quick":
                        self.game = g = self.new_game()
                        self.deals += 1
                    else:
                        if g.phase == PHASE_MATCH_OVER:
                            self.match_no += 1
                        g.next_round()
                    self.replay_rec = None    # the next round is an ordinary one
                    self.trick = {}
                    self.reset_play_counts()
                    self.review = None
                    self.base_totals = list(self.totals)
                    self.base_points = list(self.points)
                    self.snapshot_round()
                    self.new_event({"type": "deal"})
                    await self.broadcast()
                    await asyncio.sleep(1.4)
                    if g.tribute():
                        self.new_event({"type": "tribute"})
                        await self.broadcast()
                        await asyncio.sleep(1.2)
                    continue
                await self.hold()
                if self.closed:
                    break
                g = self.game      # the game may have been replaced (跳进度 / 换牌重玩)
                p = g.current
                seat = self.seats[p]
                if self.tape is not None:
                    # 录像回放: the moves come from the recording, not from the players
                    mv = self.next_tape_move(p)
                    if mv is None:
                        # 录像放完了：桌子停在这儿（不自动发下一局）
                        await self.finish_tape()
                        continue
                    gen = self.tape_gen
                    await self.wait_tape()
                    if gen != self.tape_gen:
                        continue   # the playback was jumped in the meantime: this move is dropped
                    if not self.can_run():
                        continue
                    if self.closed:
                        break
                    self._apply(p, mv, "tape")
                    self.tape_shown += 1
                    await self.broadcast()
                    continue
                if seat.kind == "ai":
                    self.deadline = None
                    t_think = time.time()
                    mv = await self.ai_turn(p)
                    rest = self.ai_delay() - (time.time() - t_think)
                    if rest > 0:
                        await asyncio.sleep(rest)
                    if not self.can_run():  # everybody left (or paused) while the AI was thinking
                        continue
                    if self.pending_redeal:  # the table was dealt again: the move is dropped
                        continue
                    if self.pending_replay:  # the round is played again: the move is dropped
                        continue
                    self._apply(p, mv)
                else:
                    mv, how = await self.human_turn(p)
                    if mv is None:  # paused or closed: decide again from the top
                        continue
                    self.deadline = None
                    self.review = None
                    if how == "normal" and self.mode == "teach" and self.hint_model and g.phase == PHASE_PLAY:
                        try:
                            self.review = await loop.run_in_executor(_executor, self.make_review, p, mv)
                        except Exception:
                            traceback.print_exc()
                    self._apply(p, mv, how)
                await self.broadcast()
        except asyncio.CancelledError:
            pass
        except Exception:
            traceback.print_exc()

    async def human_turn(self, p):
        """(move, how) for a human seat, or (None, None) when the table should pause first.
        how: "normal" (the player played), "noplay" (nothing of theirs can beat the last play,
        so passing is the only legal move), or "sys_pass" / "sys_min" / "sys_return": the clock
        ran out and the system played for the player. The AI never plays for a human: a player
        who left is waited for."""
        g = self.game
        if not self.can_run():
            return None, None
        # Nothing of theirs beats the last play: passing is the only legal move, so pass right
        # away instead of making the player sit through the clock.
        if g.phase == PHASE_PLAY:
            moves = g.legal_moves()
            if len(moves) == 1 and moves[0][0] == KIND_PASS:
                await asyncio.sleep(0.3)  # let the player see their turn for a moment
                return moves[0], "noplay"
        self.turn_started = time.time()
        self.deadline = self.turn_started + self.timeout if self.timeout > 0 else None
        while not self.inbox[p].empty():
            self.inbox[p].get_nowait()
        await self.broadcast()
        waiter = asyncio.ensure_future(self.wait_human(p))
        warned = False
        try:
            while not self.closed:
                done, _ = await asyncio.wait({waiter}, timeout=0.3)
                if done:
                    return waiter.result(), "normal"
                if self.pending_redeal:  # the table is dealt again
                    self.deadline = None
                    return None, None
                if self.pending_replay:  # the round is played again
                    self.deadline = None
                    return None, None
                if self.manual_pause:  # paused during the turn
                    self.deadline = None
                    return None, None
                if not self.can_run():  # everybody left: the table pauses until they come back
                    self.deadline = None
                    return None, None
                # the room's limit may have been changed while the turn was running
                if self.timeout > 0:
                    self.deadline = self.turn_started + self.timeout
                    left = self.deadline - time.time()
                    if not warned and left <= TIMEOUT_WARN_AT:
                        warned = True
                        await self.notify({"type": "timeout_warn", "player": p,
                                           "remain": max(1, int(left + 0.999))})
                    if time.time() > self.deadline + 0.3:
                        mv = self.sys_move(g)
                        return mv if mv else (None, None)
                elif self.deadline is not None:
                    self.deadline = None  # the limit was lifted
            return None, None
        finally:
            self.turn_started = None
            if not waiter.done():
                waiter.cancel()

    def make_review(self, p, mv):
        """Teaching mode: compare the human's move with the AI's preferred move."""
        g = self.game.copy()
        agent = get_agent(self.hint_model, self.think)
        if agent.searcher is not None:
            ev = agent.searcher.evaluate(g)  # (move, score, net_q, searched), levels
        else:
            ev = [(m, q * 3, q * 3, True) for m, q in agent.evaluate(g)]
        if len(ev) <= 1:
            return None
        kind, key, cards = mv[0], mv[1], sorted(mv[2])
        hit = None
        for i, (m, sc, nq, searched) in enumerate(ev):
            if m[0] == kind and m[1] == key and len(m[2]) == len(cards):
                if hit is None or sorted(m[2]) == cards:
                    hit = (i + 1, sc if searched else nq, searched)
                    if sorted(m[2]) == cards:
                        break
        best_m, best_s = ev[0][0], ev[0][1]
        return {"seat": p, "best": dict(self.move_info(*best_m), q=round(best_s, 3)),
                "chosen": self.move_info(kind, key, cards),
                "chosen_q": None if hit is None else round(hit[1], 3),
                "rank": None if hit is None else hit[0], "total": len(ev),
                "searched": True if hit is None else hit[2]}

    async def handle(self, seat: int, ws, msg):
        act = msg.get("action")
        if act == "hint":
            # a hint is only advice: it never plays for the player (the player still presses
            # "出牌" themselves)
            if not self.hint_model or seat < 0:
                await self.send(ws, {"type": "error", "message": "没有可用的 AI 模型"})
                return
            if self.game.current != seat or self.game.phase not in (PHASE_PLAY, PHASE_RETURN):
                await self.send(ws, {"type": "error", "message": "还没轮到你"})
                return
            hs = await asyncio.get_event_loop().run_in_executor(_executor, self.hints)
            await self.send(ws, {"type": "hints", "hints": hs, "seq": self.seq})
            return
        if act == "redeal":
            # the host, or the device that opened this table, deals again at the same level
            if not self.can_manage(self.idents.get(ws)):
                await self.send(ws, {"type": "error", "message": "只有房主或开这张桌的人可以重新发牌"})
                return
            if self.guest_limited(ws):
                await self.send(ws, {"type": "error", "message": "微信登录之后才能重新发牌"})
                return
            self.pending_redeal = True
            await self.notify({"type": "redeal"})
            return
        if act == "replay":
            # the host, or the device that opened this table, plays the round again
            if not self.can_manage(self.idents.get(ws)):
                await self.send(ws, {"type": "error", "message": "只有房主或开这张桌的人可以重玩这局"})
                return
            if self.guest_limited(ws):
                await self.send(ws, {"type": "error", "message": "微信登录之后才能重玩这局"})
                return
            self.tape = None      # the round is played again, not played back
            self.pending_replay = True
            self.replay_ended = bool(msg.get("ended"))
            await self.notify({"type": "replay"})
            return
        if act == "swap_open":
            # 重玩之前的**换牌分配界面**：一位玩家分配这一局的手牌（北/南/西/东
            # 四个入口）。分好之后点「开始重玩」才开始重打。
            # ⇒ 别的真人玩家**要等分配好了才被问**（没动过手牌就不用问）。
            if seat < 0:
                return
            if self.guest_limited(ws):
                await self.send(ws, {"type": "error", "message": "微信登录之后才能换牌重玩"})
                return
            if not self.can_swap():
                await self.send(ws, {"type": "error", "message": "这一局不能换牌重玩"})
                return
            if self.swap_owner >= 0 and self.swap_owner != seat:
                await self.send(ws, {"type": "error", "message": "已经有人在分配手牌了"})
                return
            src = self.ended_start if msg.get("ended") else self.round_start
            if src is None:
                await self.send(ws, {"type": "error", "message": "这一局不能换牌重玩"})
                return
            self.swap_owner = seat
            self.swap_ended = bool(msg.get("ended"))
            self.swap_ask = {}
            self.swap_perm = None
            self.swap_wait = None
            hands = {str(p): list(h) for p, h in enumerate(src.dealt_before_tribute())}
            await self.send(ws, {"type": "swap_open", "hands": hands, "seat": seat,
                                 "ended": self.swap_ended, "level": int(src.level)})
            return
        if act == "swap_reply":
            # 其他真人玩家点头（或者不同意）
            if seat < 0 or self.swap_owner < 0 or seat == self.swap_owner:
                return
            ok = bool(msg.get("ok"))
            self.swap_ask[seat] = ok
            if not ok:
                await self.notify({"type": "swap_cancel", "reason": "有人不同意换牌重玩"})
                self.swap_owner = -1
                self.swap_ask = {}
                self.swap_need = []
                self.swap_perm = None
                return
            waiting = [self.seats[p].name for p in self.swap_need if p not in self.swap_ask]
            await self.send_seat(self.swap_owner, {"type": "swap_state", "ok": not waiting,
                                                   "need": waiting})
            if not waiting and self.swap_wait is not None:
                # everybody agreed: play the round again with the new hands
                perm = self.swap_wait
                self.swap_wait = None
                self.swap_owner = -1
                self.swap_ask = {}
                self.swap_need = []
                self.swap_perm = perm
                self.tape = None
                self.pending_replay = True
                self.replay_ended = self.swap_ended
                await self.notify({"type": "swap_replay"})
            return
        if act == "swap_cancel":
            # 分配的人自己放弃了
            if seat < 0 or self.swap_owner != seat:
                return
            self.swap_owner = -1
            self.swap_ask = {}
            self.swap_need = []
            self.swap_perm = None
            self.swap_wait = None
            await self.notify({"type": "swap_cancel"})
            return
        if act == "swap_replay":
            # 手牌分配好了：按分配好的手牌重打这一局。
            #
            # · **手牌没动过**（perm 就是原样）⇒ 就是原来的「重玩这局」：
            #   还是房主的特权，不用问别人；
            # · **手牌换了** ⇒ 桌上的真人玩家都要点头（AI 不用）；
            #   换牌是「把别人的牌拿走」，比原样重玩更该问一声。
            if seat < 0 or self.swap_owner != seat:
                await self.send(ws, {"type": "error", "message": "只有分配手牌的人可以开始重玩"})
                return
            try:
                perm = [int(x) for x in (msg.get("perm") or [])]
            except (TypeError, ValueError):
                perm = []
            if len(perm) != 4 or sorted(perm) != [0, 1, 2, 3]:
                await self.send(ws, {"type": "error", "message": "手牌分配不对"})
                return
            same = perm == [0, 1, 2, 3]
            if same:
                # 原样重玩：和「重玩这局」一个口径（房主或开这张桌的人）
                if not self.can_manage(self.idents.get(ws)):
                    await self.send(ws, {"type": "error", "message": "只有房主或开这张桌的人可以重玩这局"})
                    return
                self.swap_owner = -1
                self.swap_ask = {}
                self.swap_need = []
                self.swap_perm = None
                self.tape = None
                self.pending_replay = True
                self.replay_ended = self.swap_ended
                await self.notify({"type": "replay"})
                return
            # 换了手牌：别的真人玩家要点头
            self.swap_need = [s.index for s in self.human_seats()
                              if s.index != seat and s.connected]
            self.swap_ask = {}
            for p in self.swap_need:
                await self.send_seat(p, {"type": "swap_ask", "owner": self.seats[seat].name,
                                         "owner_seat": seat})
            waiting = [self.seats[p].name for p in self.swap_need if p not in self.swap_ask]
            await self.send_seat(seat, {"type": "swap_state", "ok": not waiting, "need": waiting})
            if waiting:
                # 等别人点头：先记下分配，等回复
                self.swap_wait = perm
                return
            self.swap_owner = -1
            self.swap_ask = {}
            self.swap_need = []
            self.swap_perm = perm
            self.tape = None
            self.pending_replay = True
            self.replay_ended = self.swap_ended
            await self.notify({"type": "swap_replay"})
            return
        if act == "ai_log":
            # what an AI decided and why (the button next to its avatar)
            p = int(msg.get("seat", -1))
            if p < 0 or p > 3:
                return
            log = self.ai_log.get(p, [])
            await self.send(ws, {"type": "ai_log", "seat": p, "log": log,
                                 "seq": self.seq,
                                 "shown": self.tape_shown,
                                 "name": self.tape_names.get(p, "") if self.tape is not None else ""})
            return
        if act == "tape_pause":
            # pause / continue the playback (录像回放). Not the same as pausing the table.
            if self.tape is None:
                return
            self.tape_paused = bool(msg.get("on"))
            await self.broadcast()
            return
        if act == "tape_seek":
            # 跳到录像的第几手（进度条）
            if self.tape is None:
                return
            if not self.seek_tape(msg.get("to", 0)):
                return
            await self.broadcast()
            return
        if act == "tape_info":
            # 录像的每一手（进度条上标出来：谁出的、出了什么）
            if self.tape is None:
                return
            await self.send(ws, {"type": "tape_info", "total": len(self.tape),
                                 "pos": self.tape_shown, "steps": self.tape_steps()})
            return
        if act == "reveal":
            # open cards: this viewer sees every hand. The AI is not affected in any way.
            if self.guest_limited(ws):
                await self.send(ws, {"type": "error", "message": "微信登录之后才能看明牌"})
                return
            if msg.get("on"):
                self.reveal.add(ws)
            else:
                self.reveal.discard(ws)
            await self.broadcast()
            return
        if act == "set_timeout":
            # the host, or the device that opened this table, sets the turn clock
            if not self.can_manage(self.idents.get(ws)):
                await self.send(ws, {"type": "error", "message": "只有房主或开这张桌的人可以设置出牌时限"})
                return
            try:
                seconds = int(msg.get("timeout"))
            except (TypeError, ValueError):
                await self.send(ws, {"type": "error", "message": "出牌时限填错了"})
                return
            self.set_timeout(seconds)
            await self.broadcast()
            return
        if act == "end":
            # the host, the device that opened this table, or the system administrator
            if not self.can_close(self.idents.get(ws)):
                await self.send(ws, {"type": "error",
                                     "message": "只有房主、开桌的人或系统管理员可以结束牌桌"})
                return
            if seat >= 0:
                who = self.seats[seat].name
            else:
                who = "管理员" if (self.idents.get(ws) or {}).get("wx_admin") else "房主"
            await self.end(f"{who} 结束了这张牌桌")
            return
        if act in ("pause", "resume"):
            # players at the table may pause (play and stop any time); watchers only if they manage it
            if seat < 0 and not self.can_manage(self.idents.get(ws)):
                await self.send(ws, {"type": "error", "message": "观战时不能暂停牌桌"})
                return
            who = self.seats[seat].name if seat >= 0 else "房主"
            self.set_pause(act == "pause", who)
            await self.broadcast()
            return
        if act == "ready":
            if seat >= 0:
                self.seats[seat].ready = True
                await self.broadcast()
            return
        if act in ("play", "pass", "return"):
            if seat < 0:
                return
            if self.game.current != seat:
                await self.send(ws, {"type": "error", "message": "还没轮到你"})
                return
            await self.inbox[seat].put((msg, ws))
