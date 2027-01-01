"""Runs the same tests against all four stores.

1. Hand-written cases in tests/cases, with the expected results beside each command.
2. Long random traces. A simple Python model works out the right answer for every command.
"""
import glob
import os
import random
import shlex
import subprocess
import sys
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAVA = os.path.join(os.environ["JAVA_HOME"], "bin", "java") if os.environ.get("JAVA_HOME") else "java"
# UsePerfData is a monitoring file in /tmp that the tests do not need, and it can print warnings.
CPP = [os.path.join(ROOT, "build", "store_runner")]
CHECKED = [os.path.join(ROOT, "build", "store_runner_checked")]
JVM = [JAVA, "-XX:-UsePerfData", "-cp", os.path.join(ROOT, "build", "java"), "kv.StoreRunner"]
RUNNERS = [("C++ standard", CPP, "standard"), ("C++ tuned", CPP, "tuned"),
           ("C++ standard, memory checks", CHECKED, "standard"), ("C++ tuned, memory checks", CHECKED, "tuned"),
           ("Java standard", JVM, "standard"), ("Java tuned", JVM, "tuned")]
PLENTY = (200_000, 50_000, 64)  # slots, entries and slot size: enough that only the budget ever evicts


def slots_for(size, slot_bytes):
    return 1 + max(0, -(-(size - (slot_bytes - 22)) // (slot_bytes - 4)))


class Model:
    """The right answers. Slow and simple on purpose."""

    def __init__(self, budget, slots=None, max_entries=None, slot_bytes=64):
        self.budget, self.slots, self.max_entries, self.slot_bytes = budget, slots, max_entries, slot_bytes
        self.entries, self.evictions = OrderedDict(), 0

    def fits(self):
        sizes = [len(k) + len(v) for k, v in self.entries.items()]
        return (sum(sizes) <= self.budget
                and (self.slots is None or sum(slots_for(s, self.slot_bytes) for s in sizes) <= self.slots)
                and (self.max_entries is None or len(sizes) <= self.max_entries))

    def run(self, command, key=b"", value=b""):
        if command == "SET":
            size = len(key) + len(value)
            if not 1 <= len(key) <= 250 or size > self.budget or (self.slots and slots_for(size, self.slot_bytes) > self.slots):
                return "REJECTED"
            self.entries[key] = value
            self.entries.move_to_end(key)
            while not self.fits():
                self.entries.popitem(last=False)
                self.evictions += 1
            return "OK"
        if command == "GET":
            if key not in self.entries:
                return "NOT_FOUND"
            self.entries.move_to_end(key)
            return "VALUE " + to_hex(self.entries[key])
        if command == "DEL":
            return "NOT_FOUND" if self.entries.pop(key, None) is None else "OK"
        if command == "STATS":
            data = sum(len(k) + len(v) for k, v in self.entries.items())
            return f"{len(self.entries)} {data} {self.evictions}"
        return " ".join(["KEYS", *map(to_hex, self.entries)])


def to_hex(data):
    return data.hex() or "-"


def load_case(path):
    budget, commands, expected = None, [], []
    for line in open(path):
        line = line.strip()
        if line.startswith("budget "):
            budget = int(line.split()[1])
        elif line and not line.startswith("#"):
            left, right = line.split(" -> ")
            name, *args = shlex.split(left)
            commands.append((name, *(a.encode() for a in args)))
            if name == "KEYS":
                right = " ".join(["KEYS", *(to_hex(k.encode()) for k in right.split())])
            elif name == "GET" and right != "NOT_FOUND":
                right = "VALUE " + to_hex(shlex.split(right)[0].encode())
            expected.append(right)
    return budget, commands, expected


def random_trace(seed, count, key_lengths, value_lengths, pool):
    rng = random.Random(seed)
    keys = [rng.randbytes(rng.choice(key_lengths)) for _ in range(pool)]
    commands = []
    for i in range(count):
        # Squaring favours low numbers, so some keys are far more popular than others.
        key = keys[int(rng.random() ** 2 * pool)]
        kind = rng.choices(["SET", "GET", "DEL"], [45, 45, 10])[0]
        commands.append((kind, key, rng.randbytes(rng.choice(value_lengths))) if kind == "SET" else (kind, key))
        if i % 500 == 499:
            commands += [("STATS",), ("KEYS",)]
    return commands


def check(name, runner, budget, limits, commands, expected):
    label, program, kind = runner
    args = [kind, str(budget)] + ([str(n) for n in limits] if kind == "tuned" else [])
    text = "".join(" ".join([c[0], *map(to_hex, c[1:])]) + "\n" for c in commands)
    done = subprocess.run(program + args, input=text, capture_output=True, text=True, timeout=300)
    got = done.stdout.splitlines()
    for i, want in enumerate(expected):
        have = got[i] if i < len(got) else "(no output)"
        if have != want:
            return f"{name} / {label}: command {i + 1} {commands[i][0]}: expected {want[:80]}, got {have[:80]}\n{done.stderr[-1500:]}"
    if done.returncode or len(got) != len(expected):
        return f"{name} / {label}: exit code {done.returncode}\n{done.stderr[-1500:]}"
    return None


def main():
    wide_edges = [0, 89, 90, 91, 213, 214, 215, 1024]  # the same for 128-byte slots, with 16-byte keys
    edges = [0, 1, 25, 26, 27, 41, 42, 43, 85, 86, 87, 101, 102, 103, 161, 162, 163]  # around slot boundaries
    jobs = []
    for path in sorted(glob.glob(os.path.join(ROOT, "tests", "cases", "*.txt"))):
        budget, commands, expected = load_case(path)
        name = os.path.basename(path)
        model = Model(budget)
        assert [model.run(*c) for c in commands] == expected, f"the model disagrees with {name}"
        jobs.append((name, RUNNERS, budget, PLENTY, commands, expected))

    traces = [  # name, budget, tuned limits, (count, key lengths, value lengths, pool)
        ("small entries", 8_000, None, (20_000, [16], [16], 600)),
        ("slot boundaries", 20_000, None, (20_000, [1, 16, 41, 42, 43, 102, 249, 250, 251], edges, 400)),
        ("mixed sizes", 200_000, None, (6_000, [16], [0, 16, 1024, 10_240], 300)),
        ("no eviction", 10**9, None, (10_000, [8, 9, 15, 17], edges, 2_000)),
        ("out of slots", 10**9, (150, 1_000, 64), (20_000, [16, 60], edges + [9_500], 300)),
        ("out of entries", 10**9, (5_000, 97, 64), (20_000, [5, 16], [16, 200], 300)),
        ("128-byte slots", 10**9, (200, 1_000, 128), (20_000, [16, 105, 106, 107], wide_edges, 300)),
        ("1 KB slots", 50_000, (20_000, 1_000, 1088), (10_000, [16], [0, 1024, 1049, 1050, 1051, 2133, 2134, 2135], 200)),
        ("one slot", 100, (1, 1, 64), (2_000, [1, 42], [0, 16, 41], 5)),
    ]
    for seed, (name, budget, limits, shape) in enumerate(traces):
        commands = random_trace(seed, *shape)
        model = Model(budget, *(limits or ()))
        expected = [model.run(*c) for c in commands]
        runners = [r for r in RUNNERS if limits is None or r[2] == "tuned"]
        jobs.append((name, runners, budget, limits or PLENTY, commands, expected))

    checks = [(name, r, budget, limits, commands, expected)
              for name, runners, budget, limits, commands, expected in jobs for r in runners]
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        failures = [f for f in pool.map(lambda c: check(*c), checks) if f]
    for failure in failures:
        print("FAIL", failure)
    total = sum(len(c[4]) for c in checks)
    print(f"{len(checks) - len(failures)} of {len(checks)} checks passed ({total:,} commands compared)")
    sys.exit(bool(failures))


if __name__ == "__main__":
    main()
