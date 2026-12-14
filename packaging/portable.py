"""Entry point of the portable build (Windows: one .exe; Linux: one directory).

Nothing has to be installed on the target machine: the Python interpreter, the Rust engine
(guandan._core) and every dependency are bundled.

Double-click on Windows, or ./bin/start.sh on Linux: starts the battle server and opens the
browser (on Linux the browser is left alone unless --browser is given — a server has none).
It plays with the bundled model in numpy (no PyTorch, so no training). Data (models you add,
model names, records) goes to a guandan_data folder next to the program, the same place the
full install uses, so the portable build sees the same models.

`guandan --selftest` plays one round with the bundled model and exits (CI).
"""
import json
import os
import socket
import sys
import urllib.request
import webbrowser

IS_WINDOWS = sys.platform == "win32"


def exe_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.getcwd()


def running_guandan(port):
    """Version of a guandan server already listening on this port, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=2) as r:
            return json.load(r).get("version") or "?"
    except Exception:
        return None


def port_free(port):
    # SO_REUSEADDR like the server itself uses: without it a port that still has a socket in
    # TIME_WAIT (right after a restart) looks busy, and the app would move to another port
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def selftest():
    from guandan import _core, __version__
    from guandan.agents import GameAgent
    from guandan.paths import default_model
    agent = GameAgent(default_model())
    g = _core.Game(7)
    n = 0
    while g.phase not in (2, 3):
        k, key, cards = agent.choose(g)
        g.apply(k, key, list(cards))
        n += 1
    print(f"selftest ok: guandan {__version__}, numpy model {agent.numpy}, {n} moves, finished {list(g.finished)}")
    import fastapi, uvicorn, qrcode.image.svg  # noqa: F401  (the server's modules are bundled)
    from guandan.server import app  # noqa: F401
    return 0


def run_module():
    """`guandan -m guandan.train ...` — the frozen build stands in for `python -m ...`.

    The web trainer starts a run with `sys.executable -m guandan.train`; in a frozen build
    sys.executable is this program, so it has to understand the -m form itself."""
    import runpy
    args = sys.argv[1:]
    if len(args) < 2 or args[0] != "-m":
        return None
    module = args[1]
    sys.argv = [module] + args[2:]
    runpy.run_module(module, run_name="__main__", alter_sys=True)
    return 0


def main():
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    os.environ.setdefault("GUANDAN_HOME", os.path.join(exe_dir(), "guandan_data"))
    args = sys.argv[1:]
    if "--selftest" in args:
        return selftest()
    if args and args[0] == "-m":
        return run_module() or 0
    port, host = 8000, "0.0.0.0"
    for a in args:
        if a.startswith("--port="):
            port = int(a.split("=", 1)[1])
        elif a.startswith("--host="):
            host = a.split("=", 1)[1]
    # Windows opens the browser; on a Linux server there is none, so keep it closed
    # unless --browser is given.
    no_browser = ("--no-browser" in args) or (not IS_WINDOWS and "--browser" not in args)
    v = running_guandan(port)
    if v:
        print(f"掼蛋 AI（v{v}）已经在运行，直接打开浏览器。 / Guandan AI (v{v}) is already running; opening the browser.")
        if not no_browser:
            webbrowser.open(f"http://127.0.0.1:{port}/")
        return 0
    while not port_free(port) and port < 8100:
        port += 1
    from guandan.cli import main as cli
    return cli(["serve", "--host", host, "--port", str(port)] + (["--no-browser"] if no_browser else []))


if __name__ == "__main__":
    try:
        code = main() or 0
    except SystemExit as e:
        code = e.code or 0
    except KeyboardInterrupt:
        code = 0
    except BaseException:
        import traceback
        traceback.print_exc()
        code = 1
    # on Windows the window would vanish on an error, so ask for a keypress first
    if code and IS_WINDOWS and getattr(sys, "frozen", False) and "--selftest" not in sys.argv:
        try:
            input("\n出错了（见上面的信息）。按回车键关闭窗口……\nSomething went wrong (see above). Press Enter to close this window...")
        except Exception:
            pass
    sys.exit(code)
