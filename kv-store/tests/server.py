"""Runs the same protocol tests against every server, over real TCP connections.

Every server must send back exactly the same bytes, whichever language and store it uses.
"""
import os
import random
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from run import JAVA, ROOT, Model

BUDGET = 3_000_000
TUNED = ["tuned", str(BUDGET), "200000", "50000", "64"]
STANDARD = ["standard", str(BUDGET)]
CPP = [os.path.join(ROOT, "build", "server"), "0"]
CHECKED = [os.path.join(ROOT, "build", "server_checked"), "0"]
JVM = [JAVA, "-XX:-UsePerfData", "-cp", os.path.join(ROOT, "build", "java"), "kv.Server", "0"]
SERVERS = [("C++ standard", CPP + STANDARD), ("C++ tuned", CPP + TUNED),
           ("C++ standard, memory checks", CHECKED + STANDARD), ("C++ tuned, memory checks", CHECKED + TUNED),
           ("Java standard", JVM + STANDARD), ("Java tuned", JVM + TUNED)]


class Client:
    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=30)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def send(self, data):
        self.sock.sendall(data)

    def expect(self, want):
        got = b""
        while len(got) < len(want):
            part = self.sock.recv(min(len(want) - len(got), 1 << 16))
            if not part:
                break
            got += part
        if got != want:
            at = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), len(got))
            raise AssertionError(f"at byte {at} expected {want[at:at + 60]!r}, got {got[at:at + 60]!r}")

    def expect_closed(self):
        assert self.sock.recv(100) == b"", "expected the server to close the connection"
        self.sock.close()

    def ask(self, request, reply):
        self.send(request)
        self.expect(reply)


def set_(key, value):
    return b"SET %s %d\n%s\n" % (key, len(value), value)


def value(data):
    return b"VALUE %d\n%s\n" % (len(data), data)


def commands(port):
    c = Client(port)
    c.ask(b"STATS\n", b"STATS entries=0 data_bytes=0 evictions=0\n")
    c.ask(b"GET a\n", b"NOT_FOUND\n")
    c.ask(b"SET a 5\nhello\n", b"OK\n")
    c.ask(b"GET a\n", b"VALUE 5\nhello\n")
    c.ask(b"SET a 0\n\n", b"OK\n")
    c.ask(b"GET a\n", b"VALUE 0\n\n")
    everything = bytes(range(256)) + b"\nGET a\n\r\n"  # must not be mistaken for a request
    c.ask(set_(b"bytes", everything), b"OK\n")
    c.ask(b"GET bytes\r\n", value(everything))  # a carriage return before the line break is allowed
    c.ask(b"STATS\n", b"STATS entries=2 data_bytes=%d evictions=0\n" % (6 + len(everything)))
    c.ask(b"DEL a\n", b"OK\n")
    c.ask(b"DEL a\n", b"NOT_FOUND\n")
    c.ask(b"DEL bytes\n", b"OK\n")
    biggest, key = os.urandom(1 << 20), b"k" * 250
    c.ask(set_(key, biggest), b"OK\n")
    c.ask(b"GET " + key + b"\n", value(biggest))
    c.ask(b"DEL " + key + b"\n", b"OK\n")


def mistakes(port):
    c = Client(port)
    long_key = b"k" * 251
    for request, reply in [
        (b"\n", b"unknown command"), (b"HELLO\n", b"unknown command"), (b"get a\n", b"unknown command"),
        (b"STATS now\n", b"unknown command"),
        (b"GET\n", b"wrong number of arguments"), (b"GET a b\n", b"wrong number of arguments"),
        (b"DEL\n", b"wrong number of arguments"),
        (b"GET \n", b"key must be 1 to 250 bytes"), (b"DEL " + long_key + b"\n", b"key must be 1 to 250 bytes"),
        (b"SET  1\nx\n", b"key must be 1 to 250 bytes"), (set_(long_key, b"x"), b"key must be 1 to 250 bytes"),
    ]:
        c.ask(request, b"ERROR " + reply + b"\n")
    c.ask(b"GET a\n", b"NOT_FOUND\n")  # still working

    for request, reply in [  # the server cannot tell where these requests end, so it closes the connection
        (b"SET a\n", b"wrong number of arguments"), (b"SET\n", b"wrong number of arguments"),
        (b"SET a x\n", b"bad length"), (b"SET a -1\n", b"bad length"), (b"SET a \n", b"bad length"),
        (b"SET a 1 2\n", b"bad length"),
        (b"SET a 1048577\n", b"value too long"), (b"SET a 99999999999999999999\n", b"value too long"),
        (b"SET a 1\nxy\n", b"value must end with a line break"), (b"x" * 512, b"line too long"),
    ]:
        c = Client(port)
        # The flood behind it must neither be served nor stop the error from arriving.
        c.ask(request + b"GET a\n" * 20_000, b"ERROR " + reply + b"\n")
        c.expect_closed()


def pieces(port):
    """Requests arriving a byte at a time, or many at once."""
    c = Client(port)
    for byte in set_(b"slow", b"one\ntwo") + b"GET slow\n":
        c.send(bytes([byte]))
    c.expect(b"OK\n" + value(b"one\ntwo"))
    c.ask(b"GET slow\n" * 5_000, value(b"one\ntwo") * 5_000)
    c.ask(b"DEL slow\n", b"OK\n")


def slow_reader(port):
    """A client that asks for 40 MB before reading any of it must not hold up the others."""
    c, other = Client(port), Client(port)
    data = os.urandom(10_240)
    c.ask(set_(b"big", data), b"OK\n")
    sender = threading.Thread(target=c.send, args=(b"GET big\n" * 4_000,))
    sender.start()
    for _ in range(200):
        other.ask(b"GET none\n", b"NOT_FOUND\n")
    c.expect(value(data) * 4_000)
    sender.join()
    c.ask(b"DEL big\n", b"OK\n")


def goodbyes(port):
    c = Client(port)  # finishes sending, then reads
    c.send(b"GET a\n" * 1_000 + b"GET unfinis")
    c.sock.shutdown(socket.SHUT_WR)
    c.expect(b"NOT_FOUND\n" * 1_000)
    c.expect_closed()
    for request in [b"", b"GET a", b"SET a 100\nabc", b"GET a\n" * 1_000]:  # vanishes
        c = Client(port)
        c.send(request)
        c.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\1\0\0\0\0\0\0\0")
        c.sock.close()
    Client(port).ask(b"GET a\n", b"NOT_FOUND\n")


def request_bytes(command):
    return set_(*command[1:]) if command[0] == "SET" else b" ".join([command[0].encode(), *command[1:]]) + b"\n"


def reply_bytes(answer):
    kind, _, rest = answer.partition(" ")
    if kind == "VALUE":
        return value(bytes.fromhex(rest.replace("-", "")))
    return b"ERROR entry too big for this store\n" if kind == "REJECTED" else answer.encode() + b"\n"


def random_traffic(port):
    """Random requests, checked against the same Python model as the stores, with plenty of evictions."""
    rng = random.Random(1)
    model = Model(BUDGET)
    keys = [b"key%d" % i * rng.randint(1, 20) for i in range(800)]
    lengths = [0, 1, 16, 1024, 10_240, 30_000]

    def traffic(count):
        for _ in range(count):
            kind = rng.choices(["SET", "GET", "DEL"], [60, 35, 5])[0]
            key = keys[int(rng.random() ** 2 * len(keys))]
            command = (kind, key, rng.randbytes(rng.choice(lengths))) if kind == "SET" else (kind, key)
            yield request_bytes(command), reply_bytes(model.run(*command))

    clients = [Client(port) for _ in range(50)]
    for request, reply in traffic(3_000):  # one request at a time, from any of 50 clients
        rng.choice(clients).ask(request, reply)
    requests, replies = map(b"".join, zip(*traffic(1_500)))  # one client, cut at random points
    sender = threading.Thread(target=send_in_pieces, args=(clients[0], requests, rng))
    sender.start()
    clients[0].expect(replies)
    sender.join()
    entries, data, evictions = model.run("STATS").split()
    assert int(evictions) > 100
    clients[1].ask(b"STATS\n", f"STATS entries={entries} data_bytes={data} evictions={evictions}\n".encode())


def send_in_pieces(client, data, rng):
    at = 0
    while at < len(data):
        size = rng.choice([1, 7, 100, 5_000, 100_000])
        client.send(data[at:at + size])
        at += size


def too_big(port):
    Client(port).ask(set_(b"a", b"x" * 100) + b"GET a\n", b"ERROR entry too big for this store\nNOT_FOUND\n")


def check(server):
    name, command = server
    results = []
    # "too big" needs a store smaller than the largest value, so it gets a server of its own.
    small = [*command[:-len(TUNED)], "tuned", "50", "10", "10", "64"] if TUNED[0] in command else [*command[:-1], "50"]
    for command, tests in [(command, [commands, mistakes, pieces, slow_reader, goodbyes, random_traffic]), (small, [too_big])]:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        port = int(process.stdout.readline().split()[1])
        for test in tests:
            try:
                test(port)
                results.append(None)
            except Exception as e:
                results.append(f"FAIL {name} / {test.__name__}: {type(e).__name__}: {e}")
        alive = process.poll() is None
        process.terminate()
        errors = process.communicate()[1]
        if not alive or errors:
            results.append(f"FAIL {name}: {'printed errors' if alive else 'crashed'}:\n{errors[-2000:]}")
    return results


def main():
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        results = [r for group in pool.map(check, SERVERS) for r in group]
    failures = [r for r in results if r]
    print(*failures, sep="\n", end="\n" if failures else "")
    print(f"{len(results) - len(failures)} of {len(results)} server checks passed")
    sys.exit(bool(failures))


if __name__ == "__main__":
    main()
