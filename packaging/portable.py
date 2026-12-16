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

# Imported at module level on purpose: PyInstaller only bundles the multiprocessing
# runtime hook (which diverts the helper processes) when it sees the import.
import multiprocessing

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


def mp_child_guard():
    """Handle the child processes that multiprocessing starts.

    Training spawns actor processes (torch.multiprocessing, spawn context) and every
    spawn re-launches this program:

      * the worker child:
        "program --multiprocessing-fork tracker_fd=.. pipe_handle=.."
        -> multiprocessing.freeze_support() takes over and runs the worker;
      * the resource tracker:
        "program -B -S -I -c 'from multiprocessing.resource_tracker import main;main(N)'"
        PyInstaller's own runtime hook usually diverts this one, but it compares the
        interpreter flags against subprocess._args_from_interpreter_flags(), which does
        not match what multiprocessing actually passes, so the helper would run main()
        again -- and start a second server. We divert it ourselves.

    Without this, a frozen build that trains turns into a process bomb: every child
    runs main() again and spawns a child of its own.
    """
    argv = sys.argv
    if "-c" in argv:
        i = argv.index("-c")
        cmd = argv[i + 1] if i + 1 < len(argv) else ""
        if "multiprocessing.resource_tracker" in cmd:
            import multiprocessing.resource_tracker as rt
            try:
                n = int(cmd.rsplit("main(", 1)[1].split(")")[0])
            except Exception:
                n = 0
            rt.main(n)
            os._exit(0)
        if "multiprocessing.spawn" in cmd:
            import multiprocessing.spawn as sp
            sp.spawn_main()
            os._exit(0)
    if getattr(sys, "frozen", False):
        # The child of a spawn must not import the parent's __main__ again: in a frozen
        # build that would run this file a second time. Pretending __main__ is a module
        # makes multiprocessing skip that step (it only skips it for a .exe on Windows).
        mod = sys.modules.get("__main__")
        if mod is not None and getattr(mod, "__spec__", None) is None:
            import importlib.machinery
            mod.__spec__ = importlib.machinery.ModuleSpec("__main__", None)
        multiprocessing.freeze_support()


def main():
    mp_child_guard()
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
