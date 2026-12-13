"""End-to-end smoke test of the battle server: a real uvicorn, a real WebSocket, a real table.

Run:  .venv/bin/python scripts/smoke_room.py
"""
import asyncio
import json
import os
import socket
import sys
import threading
import time
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "python"))

from websockets.asyncio.client import connect  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read())


async def main():
    server = None
    if len(sys.argv) > 1:
        # test a server that is already running (e.g. the Android one: android/server)
        base = sys.argv[1].rstrip("/")
    else:
        import uvicorn
        from guandan.server.app import app

        port = free_port()
        cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = uvicorn.Server(cfg)
        th = threading.Thread(target=server.run, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            get(base + "/api/info")
            break
        except Exception:
            await asyncio.sleep(0.1)
    else:
        raise SystemExit("the server did not come up")

    ok = True
    seen = set()

    def check(cond, what):
        nonlocal ok
        if not cond:
            ok = False
        if what in seen:      # the same check comes up again on the next turn
            return
        seen.add(what)
        print(("  ok   " if cond else "  FAIL ") + what)

    # ---- a table with one human and three AIs, no limit on the clock
    r = post(base + "/api/room/create", {
        "mode": "real", "length": "quick", "model": "", "ai_speed": 3,
        "timeout": 0, "seats": [{"kind": "human"}, {"kind": "ai"}, {"kind": "ai"}, {"kind": "ai"}],
        "name": "smoke", "host_plays": True,
    })
    room, token = r["room"], r["token"]
    print(f"table {room}")

    async with connect(f"{base.replace('http', 'ws')}/ws?room={room}&token={token}") as ws:
        states, events, hints = [], [], []
        my_seat = None
        deadline_seen = None
        t0 = time.time()
        played = False
        while time.time() - t0 < 60:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=20)
            except asyncio.TimeoutError:
                break
            m = json.loads(raw)
            if m["type"] == "state":
                states.append(m)
                my_seat = m["you"]
                if m["status"] == "playing" and m["current"] == my_seat and m["phase"] == 1:
                    # the human's turn: no clock in an unlimited table
                    deadline_seen = m.get("deadline")
                    check(m.get("unlimited") is True, "the table is unlimited")
                    check(m.get("timeout") == 0, "the clock is 0 (no limit)")
                    check(m.get("hint_available") is True, "hints are available in a real game")
                    # ask for a hint (advice only)
                    await ws.send(json.dumps({"action": "hint"}))
            elif m["type"] == "hints":
                hints.append(m)
                # the hint only picks cards: the player still has to press "play"
                if m["hints"] and not played:
                    played = True
                    best = m["hints"][0]
                    if best["kind"] == 0:
                        await ws.send(json.dumps({"action": "pass"}))
                    else:
                        await ws.send(json.dumps({"action": "play", "cards": best["cards"],
                                                  "kind": best["kind"], "key": best["key"]}))
            elif m["type"] == "error":
                print("  error from the server:", m.get("message"))
            if states and states[-1].get("phase", 0) >= 2:
                break

        check(bool(states), "the table sent its state")
        check(deadline_seen is None, "no deadline in an unlimited table")
        check(bool(hints), "the hint arrived")
        check(played, "the human played a card from the hint")
        # the AI played on its own: nobody played for the human
        plays = [s["event"] for s in states if s.get("event", {}).get("type") in ("play", "pass")]
        check(all(e.get("how") != "auto" for e in plays), "the AI never played for the human")
        # an automatic pass (nothing could beat the last play) is a pass
        noplay = [e for e in plays if e.get("how") == "noplay"]
        check(all(e.get("kind") == 0 for e in noplay), "an automatic pass is a pass")

    # ---- the host changes the clock
    r2 = post(base + "/api/room/create", {
        "mode": "real", "length": "quick", "model": "", "ai_speed": 3, "timeout": 15,
        "seats": [{"kind": "human"}, {"kind": "ai"}, {"kind": "ai"}, {"kind": "ai"}],
        "name": "smoke2", "host_plays": True,
    })
    room2, token2 = r2["room"], r2["token"]
    info = get(base + "/api/room?id=" + room2)
    check(info.get("timeout") == 15, "the clock comes from the room creation")
    check(info.get("unlimited") is False, "the table is not unlimited")

    async with connect(f"{base.replace('http', 'ws')}/ws?room={room2}&token={token2}") as ws:
        await asyncio.sleep(0.5)
        await ws.send(json.dumps({"action": "set_timeout", "timeout": 30}))
        await asyncio.sleep(0.5)
        info = get(base + "/api/room?id=" + room2)
        check(info.get("timeout") == 30, "the host changed the clock")
        await ws.send(json.dumps({"action": "set_timeout", "timeout": 0}))
        await asyncio.sleep(0.5)
        info = get(base + "/api/room?id=" + room2)
        check(info.get("timeout") == 0, "the host lifted the clock")

    # ---- open cards: the viewer sees every hand, and only that viewer
    r4 = post(base + "/api/room/create", {
        "mode": "real", "length": "quick", "model": "", "ai_speed": 3, "timeout": 0,
        "seats": [{"kind": "human"}, {"kind": "ai"}, {"kind": "ai"}, {"kind": "ai"}],
        "name": "smoke4", "host_plays": True,
    })
    room4, token4 = r4["room"], r4["token"]
    async with connect(f"{base.replace('http', 'ws')}/ws?room={room4}&token={token4}") as ws:
        await asyncio.sleep(0.5)
        await ws.send(json.dumps({"action": "reveal", "on": True}))
        revealed_state = None
        t0 = time.time()
        while time.time() - t0 < 10:
            m = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            if m.get("type") == "state" and m.get("revealed"):
                revealed_state = m
                break
        check(revealed_state is not None, "the open-cards mode turned on")
        if revealed_state:
            check(len(revealed_state["hands"]) == 3, "every other hand is visible (the three AIs)")
            check("0" not in revealed_state["hands"], "the viewer still gets their own hand separately")
        await ws.send(json.dumps({"action": "reveal", "on": False}))
        plain_state = None
        t0 = time.time()
        while time.time() - t0 < 10:
            m = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            if m.get("type") == "state" and not m.get("revealed"):
                plain_state = m
                break
        check(plain_state is not None, "the open-cards mode turned off")
        if plain_state:
            check(len(plain_state["hands"]) == 0, "the other hands are hidden again")

    # ---- deal again at the same level
    r5 = post(base + "/api/room/create", {
        "mode": "real", "length": "quick", "model": "", "ai_speed": 3, "timeout": 0,
        "seats": [{"kind": "human"}, {"kind": "ai"}, {"kind": "ai"}, {"kind": "ai"}],
        "name": "smoke5", "host_plays": True,
    })
    room5, token5 = r5["room"], r5["token"]
    async with connect(f"{base.replace('http', 'ws')}/ws?room={room5}&token={token5}") as ws:
        before = None
        t0 = time.time()
        while time.time() - t0 < 15 and before is None:
            m = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            if m.get("type") == "state" and m.get("status") == "playing":
                before = m
        check(before is not None, "the table is playing")
        await ws.send(json.dumps({"action": "redeal"}))
        after = None
        t0 = time.time()
        while time.time() - t0 < 15 and after is None:
            m = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            if m.get("type") == "state" and (m.get("event") or {}).get("redeal"):
                after = m
        check(after is not None, "the table was dealt again")
        if before and after:
            check(after["level"] == before["level"], "the level card is the same")
            check(after["hand"] != before["hand"], "the cards are new")
            check(len(after["hand"]) == len(before["hand"]), "the hand has the same size")

    # ---- two humans and a clock: the slow one is warned, the system plays for them
    r3 = post(base + "/api/room/create", {
        "mode": "real", "length": "quick", "model": "", "ai_speed": 3, "timeout": 5,
        "seats": [{"kind": "human"}, {"kind": "human"}, {"kind": "ai"}, {"kind": "ai"}],
        "name": "smoke3", "host_plays": True,
    })
    room3, token3 = r3["room"], r3["token"]
    j = post(base + "/api/room/join", {"room": room3, "seat": 1, "name": "guest"})
    token3b = j["token"]
    warned, sys_play = [], []
    async with connect(f"{base.replace('http', 'ws')}/ws?room={room3}&token={token3}") as ws1:
        async with connect(f"{base.replace('http', 'ws')}/ws?room={room3}&token={token3b}") as ws2:
            t0 = time.time()
            while time.time() - t0 < 40 and not sys_play:
                for ws in (ws1, ws2):
                    try:
                        m = json.loads(await asyncio.wait_for(ws.recv(), timeout=0.2))
                    except asyncio.TimeoutError:
                        continue
                    if m["type"] == "timeout_warn":
                        warned.append(m)
                    if m["type"] == "state":
                        ev = m.get("event") or {}
                        if ev.get("how", "").startswith("sys_"):
                            sys_play.append(ev)
                await asyncio.sleep(0.05)
    check(bool(warned), "the other player was warned before the clock ran out")
    check(bool(sys_play), "the system played for the player whose clock ran out")
    if sys_play:
        check(sys_play[0]["how"] in ("sys_pass", "sys_min", "sys_return"),
              f"the system move is a system move ({sys_play[0]['how']})")

    if server is not None:
        server.should_exit = True
    print("\n" + ("ALL OK" if ok else "SOMETHING FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
