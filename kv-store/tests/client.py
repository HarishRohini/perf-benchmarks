"""Checks the load client itself, against a real server and against fake ones that misbehave."""
import json
import os
import socket
import subprocess
import sys
import threading
import time

from run import ROOT

CLIENT = os.path.join(ROOT, "build", "load_client")
SERVER = os.path.join(ROOT, "build", "server")


def client(mode, port, **options):
    args = [CLIENT, mode, "--port", str(port)]
    for name, v in options.items():
        args += ["--" + name.replace("_", "-")] + ([] if v is True else [str(v)])
    done = subprocess.run(args, capture_output=True, text=True, timeout=60)
    return done.returncode, json.loads(done.stdout)


def real_server(budget, test):
    process = subprocess.Popen([SERVER, "0", "standard", str(budget)], stdout=subprocess.PIPE, text=True)
    try:
        test(int(process.stdout.readline().split()[1]))
    finally:
        process.kill()


def normal_use(port):
    code, got = client("preload", port, keys=5_000, value=1024)
    assert code == 0 and got["replies"] == 5_000, got
    with socket.create_connection(("127.0.0.1", port)) as s:
        s.sendall(b"STATS\n")
        assert b"entries=5000 " in s.recv(200), "preload must set every key exactly once"
    code, got = client("run", port, keys=5_000, value=1024, seconds=1, series=100)
    assert code == 0 and got["hits"] == got["gets"] and got["replies"] > 1_000, got
    assert 0.78 < got["gets"] / got["replies"] < 0.82 and len(got["series"]) == 10, got
    code, got = client("run", port, keys=5_000, value=1024, seconds=1, rate=2_000)
    assert code == 0 and got["replies"] == 2_000, got
    code, got = client("run", port, keys=5_000, value=1024, seconds=0.5, pipeline=16, connections=7, threads=2)
    assert code == 0 and got["hits"] == got["gets"], got


def other_sizes(port):
    code, got = client("run", port, keys=2_000, value="mixed", seconds=1)
    assert code == 0 and got["hits"] > 0, got


def filled_misses(port):
    # A store too small for every key: misses get filled, and popular keys keep the hit rate well above 10%.
    code, got = client("run", port, keys=100_000, value=10_240, seconds=1, fill_misses=True, pipeline=4)
    assert code == 0 and 0.2 < got["hits"] / got["gets"] < 0.95, got


def new_seeds(port):
    # With plenty of keys still unseen, a new seed must not repeat the requests that came before.
    code, got = client("run", port, keys=10_000_000, value=16, seconds=0.5, fill_misses=True, seed=5)
    code, got = client("run", port, keys=10_000_000, value=16, seconds=0.5, fill_misses=True, seed=6)
    assert code == 0 and 0.2 < got["hits"] / got["gets"] < 0.95, got


def fake_server(answer):
    listener = socket.create_server(("127.0.0.1", 0))

    def serve(s):
        try:
            while data := s.recv(65536):
                answer(s, data)
        except OSError:
            pass

    def accept():
        while True:
            threading.Thread(target=serve, args=(listener.accept()[0],), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    return listener.getsockname()[1]


def frozen_server():
    """A 300 ms freeze must be charged to every request that fell due during it, not just to one."""
    begin = []

    def answer(s, data):
        begin.append(time.time())
        since = time.time() - begin[0]
        if 0.4 < since < 0.7:
            time.sleep(0.7 - since)
        s.sendall(b"NOT_FOUND\n")

    code, got = client("run", fake_server(answer), keys=10, value=16, seconds=1.5, rate=500, gets=100, connections=4)
    assert code == 0 and got["replies"] == 750, got
    # The freeze covers a fifth of the run, so about one request in ten waits at least 150 ms.
    assert got["us"]["max"] > 250_000 and got["us"]["p90"] > 50_000 and got["us"]["p50"] < 50_000, got


def lying_server():
    code, got = client("run", fake_server(lambda s, d: s.sendall(b"VALUE 16\n" + b"x" * 16 + b"\n")),
                       keys=10, value=16, seconds=0.3, gets=100, connections=2)
    assert code == 1 and got["wrong"] > 0, got
    code, got = client("run", fake_server(lambda s, d: s.sendall(b"ERROR no\n")), keys=10, value=16, seconds=0.3)
    assert code == 1 and got["wrong"] > 0, got


def vanishing_server():
    code, got = client("run", fake_server(lambda s, d: s.close()), keys=10, value=16, seconds=0.3)
    assert code == 1 and got["problem"] and got["missing"] > 0, got


def main():
    tests = [("normal use", lambda: real_server(10**9, normal_use)), ("other sizes", lambda: real_server(10**8, other_sizes)),
             ("filled misses", lambda: real_server(10**8, filled_misses)),
             ("new seeds", lambda: real_server(10**8, new_seeds)),
             ("frozen server", frozen_server), ("lying server", lying_server), ("vanishing server", vanishing_server)]
    failures = 0
    for name, test in tests:
        try:
            test()
        except Exception as e:
            failures += 1
            print(f"FAIL load client / {name}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failures} of {len(tests)} load client checks passed")
    sys.exit(bool(failures))


if __name__ == "__main__":
    main()
