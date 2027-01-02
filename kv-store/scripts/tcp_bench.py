"""Benchmarks the servers over TCP and saves everything in results/tcp.json. Run it with scripts/bench_tcp.sh.

This runs in a container of its own. It starts each server in another container through Docker, and reads the
server's CPU and memory from outside, so that measuring does not use up the server's memory limit.
The server gets the last two cores. The load client gets the first two.

Options: --stages NAMES (comma separated, default all), --repeats N (default 5), --quick (short runs, for a trial).
Stages already in tcp.json are kept unless they are named.
"""
import argparse
import http.client
import json
import os
import random
import re
import signal
import socket
import statistics
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "results", "tcp.json")
CLIENT = os.path.join(ROOT, "build", "load_client")
SIZES = [16, 1024, 10_240]
KEY = 16
TICK = os.sysconf("SC_CLK_TCK")
CPUS = sorted(os.sched_getaffinity(0))
CLIENT_CORES, SERVER_CORES = ",".join(map(str, CPUS[:2])), ",".join(map(str, CPUS[-2:]))

# Java settings that leave as much of 64 MB as possible for data. Only the capacity search uses the whole list;
# it picks the best for each store. C1 is Java's lighter compiler, and -Xmn sets the space for new objects.
SMALL = ["-XX:+UseSerialGC", "-XX:+UseCompactObjectHeaders", "-XX:TieredStopAtLevel=1"]
PRESETS = {"standard": [[*SMALL, f"-Xmx{h}m", f"-Xmn{n}m"] for h, n in [(40, 6), (44, 6), (48, 4)]],
           "tuned": [[*SMALL, f"-Xmx{h}m", f"-Xmn{n}m"] for h, n in [(44, 2), (48, 2), (51, 2)]]}
VERSIONS = {"C++ standard": ("cpp", "standard"), "C++ tuned": ("cpp", "tuned"),
            "Java standard": ("java", "standard"), "Java tuned": ("java", "tuned"),
            "Java standard, set up for 64 MB": ("small", "standard"), "Java tuned, set up for 64 MB": ("small", "tuned")}
FOUR = list(VERSIONS)[:4]
NEW_BEST = "-XX:+UseCompactObjectHeaders"

results = {}
quick = False


def log(*words):
    print(time.strftime("%H:%M:%S", time.gmtime()), *words, flush=True)


def secs(n):
    return max(0.5, n / 5) if quick else n


# --- Docker, over its socket ---

class DockerSocket(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect("/var/run/docker.sock")


def docker(method, path, body=None):
    c = DockerSocket("localhost", timeout=60)
    c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
    answer = c.getresponse()
    data = answer.read()
    if answer.status >= 400 and answer.status not in (404, 409):
        raise RuntimeError(f"docker {method} {path}: {answer.status} {data[:300]}")
    return data


class Server:
    """One server in a container, with a memory limit and its own cores."""

    def __init__(self, version, entries, value, memory_mb=64, cores=SERVER_CORES, port=7700, java=(), shape=None, cpp="server"):
        language, kind = VERSIONS[version]
        if shape is None:  # tuned stores get exactly the space they need
            entry = KEY + value
            shape = (entries * entry, entries, entries, (22 + entry + 63) // 64 * 64)
        store = [kind, *map(str, shape if kind == "tuned" else shape[:1])]
        if language == "cpp":
            command = [f"build/{cpp}", str(port), *store]
        else:
            if language == "small" and not java:
                java = results["capacity"][version][str(value)]["java"]
            command = ["java", "-Xlog:gc,safepoint:file=/tmp/gc.log", *java, "-cp", "build/java", "kv.Server", str(port), *store]
        self.port, self.name = port, f"kv-bench-{port}"
        docker("DELETE", f"/containers/{self.name}?force=true")
        docker("POST", f"/containers/create?name={self.name}", {
            "Image": "kv-store", "Cmd": command, "HostConfig": {
                "Memory": memory_mb << 20, "MemorySwap": memory_mb << 20, "CpusetCpus": cores, "NetworkMode": "host"}})
        self.launched = time.time()
        docker("POST", f"/containers/{self.name}/start")
        self.pid = self.state()["Pid"]
        while time.time() < self.launched + 20 and self.running():
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.002)

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        why = self.why_stopped() if kind else None
        docker("DELETE", f"/containers/{self.name}?force=true")
        if why:
            raise RuntimeError(f"the server stopped: {why}") from error

    def state(self):
        return json.loads(docker("GET", f"/containers/{self.name}/json"))["State"]

    def running(self):
        return self.state()["Running"]

    def logs(self):
        data, text = docker("GET", f"/containers/{self.name}/logs?stdout=1&stderr=1"), b""
        while data:  # each piece has an 8-byte header that ends with its length
            size = int.from_bytes(data[4:8], "big")
            text, data = text + data[8:8 + size], data[8 + size:]
        return text.decode(errors="replace")

    def why_stopped(self):
        for _ in range(20):  # Docker can take a moment to record it
            state = self.state()
            if not state["Running"]:
                break
            time.sleep(0.1)
        else:
            return None
        if state["OOMKilled"]:
            return "killed by Docker for using too much memory"
        return "Java ran out of heap" if "OutOfMemoryError" in self.logs() else f"exit code {state['ExitCode']}"

    def stop(self):
        docker("POST", f"/containers/{self.name}/stop?t=10")

    def ask(self, line):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as s:
            s.sendall(line.encode())
            return s.recv(4096).decode()

    def entries(self):
        return int(re.search(r"entries=(\d+)", self.ask("STATS\n")).group(1))

    def gc_log(self):
        try:
            with open(f"/proc/{self.pid}/root/tmp/gc.log") as f:
                return f.read()
        except OSError:
            return ""

    def cgroup_bytes(self, v1, v2):
        root = f"/proc/{self.pid}/root/sys/fs/cgroup"
        for path in (f"{root}/memory/{v1}", f"{root}/{v2}"):
            if os.path.exists(path):
                return int(open(path).read())
        return None

    def snapshot(self):
        proc = f"/proc/{self.pid}"
        shot = {"at": time.time(), "threads": {}, "gc_log": len(self.gc_log())}
        fields = open(f"{proc}/stat").read().rsplit(") ", 1)[1].split()
        shot.update(minor_faults=int(fields[7]), major_faults=int(fields[9]), user=int(fields[11]) / TICK, system=int(fields[12]) / TICK)
        for task in os.listdir(f"{proc}/task"):
            try:
                stat = open(f"{proc}/task/{task}/stat").read()
                status = open(f"{proc}/task/{task}/status").read()
            except OSError:  # a thread that has just ended
                continue
            name, rest = stat[stat.index("(") + 1:stat.rindex(")")], stat.rsplit(") ", 1)[1].split()
            switches = sum(map(int, re.findall(r"ctxt_switches:\s+(\d+)", status)))
            shot["threads"][task] = [job_of(name), (int(rest[11]) + int(rest[12])) / TICK, switches]
        status = open(f"{proc}/status").read()
        shot["resident"], shot["resident_peak"] = (int(re.search(rf"{f}:\s+(\d+)", status).group(1)) << 10 for f in ("VmRSS", "VmHWM"))
        shot["cgroup"] = self.cgroup_bytes("memory.usage_in_bytes", "memory.current")
        shot["cgroup_peak"] = self.cgroup_bytes("memory.max_usage_in_bytes", "memory.peak")
        return shot


def job_of(thread):
    if re.match(r"VM Thread|GC |G1 |Z[A-Z]|Shenandoah", thread):
        return "collecting"
    return "compiling" if re.match(r"C[12] Comp", thread) else "serving" if thread in ("java", "server", "server_countin") else "other"


def load(mode, port, cores=CLIENT_CORES, **options):
    args = ["taskset", "-c", cores, CLIENT, mode, "--port", str(port)]
    for name, v in options.items():
        args += ["--" + name.replace("_", "-")] + ([] if v is True else [str(v)])
    done = subprocess.run(args, capture_output=True, text=True, timeout=180)
    if done.returncode == 2:
        return {"problem": done.stderr.strip(), "replies": 0, "per_second": 0, "wrong": 0, "missing": 0}
    return json.loads(done.stdout)


def must(got):
    if got["problem"] or got["wrong"] or got["missing"]:
        raise RuntimeError(f"the load client reported a problem: { {k: got[k] for k in ('problem', 'wrong', 'missing')} }")
    return got


def retried(what, work):
    """Near the memory limit a server can die. That is a result too, so it is recorded before trying again."""
    for _ in range(3):
        try:
            return work()
        except (RuntimeError, OSError, AttributeError) as e:
            log("failed:", what, e)
            results.setdefault("failures", []).append([what, str(e)])
    raise RuntimeError(f"{what} failed three times")


def measured(server, **options):
    """Runs the load client, and adds what the server used while it ran."""
    before = server.snapshot()
    got = must(load("run", server.port, **{"seed": 2, **options}))
    after = server.snapshot()
    n = got["replies"]
    got.pop("series")
    jobs, switches = {}, 0
    for task, (job, cpu, count) in after["threads"].items():
        _, cpu0, count0 = before["threads"].get(task, (job, 0, 0))
        jobs[job] = jobs.get(job, 0) + cpu - cpu0
        switches += count - count0
    user, system = after["user"] - before["user"], after["system"] - before["system"]
    got.update(
        cpu_us=(user + system) / n * 1e6, user_us=user / n * 1e6, system_us=system / n * 1e6,
        cores=(user + system) / (after["at"] - before["at"]), jobs_us={j: s / n * 1e6 for j, s in jobs.items()},
        switches_per_1000=switches / n * 1000, minor_faults=after["minor_faults"] - before["minor_faults"],
        major_faults=after["major_faults"] - before["major_faults"],
        **{k: after[k] for k in ("resident", "resident_peak", "cgroup", "cgroup_peak")},
        gc=read_gc(server.gc_log()[before["gc_log"]:], after["at"] - before["at"], n))
    return got


def read_gc(text, seconds, requests):
    """Pauses come from the safepoint log, which covers every collector and every other reason Java stops."""
    pauses = sorted(int(ns) / 1e6 for ns in re.findall(r"Total:\s*(\d+) ns", text))
    unit = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30}
    heap = [(int(a) * unit[u], int(b) * unit[v]) for a, u, b, v in re.findall(r"(\d+)([KMG])->(\d+)([KMG])\(", text)]
    allocated = sum(max(0, nxt[0] - prev[1]) for prev, nxt in zip(heap, heap[1:]))
    return {"pauses": len(pauses), "total_ms": sum(pauses), "share": sum(pauses) / 1000 / seconds,
            "p99_ms": pauses[max(0, -(-len(pauses) * 99 // 100) - 1)] if pauses else 0, "longest_ms": pauses[-1] if pauses else 0,
            "collections": len(set(re.findall(r"GC\((\d+)\)", text))), "allocated_per_request": allocated / requests}


# --- Stages ---

def capacity(lane=0, versions=None):
    """The most entries each version holds in 64 MB while answering at no less than half its normal speed."""
    core, client_core, port = str(CPUS[-2 + lane]), str(CPUS[lane]), 7710 + lane
    found = {}
    for version, value in versions:
        language, kind = VERSIONS[version]
        traffic = dict(value=value, pipeline=4, threads=1, seconds=secs(4))

        def attempt(n, java, memory=64):
            try:
                with Server(version, n, value, memory, core, port, java) as s:
                    got = load("preload", port, client_core, keys=n * 5 // 4, value=value)
                    if not got["problem"]:
                        load("run", port, client_core, keys=n * 3 // 2, **traffic)
                        got = load("run", port, client_core, keys=n * 3 // 2, seed=2, **traffic)
                    return got["per_second"], got["problem"] and (s.why_stopped() or got["problem"]), got["problem"] or s.entries()
            except (OSError, AttributeError, RuntimeError) as e:
                return 0, f"failed: {e}", 0

        best = None
        for java in PRESETS[kind] if language == "small" else [()]:
            normal = attempt(20_000 if value == 16 else 2_000, [*java, "-Xmx128m"] if java else java, 512)[0]
            entry = KEY + value
            low, high, failures = 0, (62 << 20) // entry, {}
            while high - low > max(2, high * 0.02):
                n = (low + high) // 2
                speed, problem, _ = attempt(n, java)
                if not problem and speed < normal / 2:
                    problem = "less than half speed"
                if problem:
                    high = n
                    failures[n] = problem
                else:
                    low = n
            while low > 0:  # near the limit, one success can be luck
                tries = [attempt(low, java) for _ in range(3)]
                bad = [p or "less than half speed" for s, p, _ in tries if p or s < normal / 2]
                if not bad:
                    break
                failures[low] = bad[0]
                low = int(low * 0.97)
            log("capacity", version, value, java, low, "then", failures.get(min(failures)) if failures else "-")
            if best is None or low > best["entries"]:
                best = {"entries": low, "java": list(java), "normal_per_second": normal,
                        "above_it": [failures[k] for k in sorted(failures)]}
        found.setdefault(version, {})[str(value)] = best
    return found


def capacity_stage():
    """Two searches at a time, each with a core for the server and one for the client. Nothing here is timed closely."""
    from concurrent.futures import ThreadPoolExecutor
    jobs = [(v, size) for v in VERSIONS for size in SIZES]
    merged = {}
    with ThreadPoolExecutor(2) as pool:
        for part in pool.map(capacity, [0, 1], [jobs[0::2], jobs[1::2]]):
            for version, sizes in part.items():
                merged.setdefault(version, {}).update(sizes)
    return merged


def common(value):
    """An entry count that every version can hold in 64 MB with a little to spare."""
    return int(min(results["capacity"][v][str(value)]["entries"] for v in VERSIONS) * 0.8)


CONDITIONS = {  # name: memory limit, server cores, connections, requests in flight on each
    "base": (64, SERVER_CORES, 50, 1),
    "512 MB": (512, SERVER_CORES, 50, 1),
    "1 core": (64, str(CPUS[-1]), 50, 1),
    "1 connection": (64, SERVER_CORES, 1, 1),
    "16 in flight": (64, SERVER_CORES, 50, 16),
}


def speed_stage(repeats):
    jobs = [("base", size, v) for size in SIZES for v in VERSIONS] + [(c, 16, v) for c in list(CONDITIONS)[1:] for v in VERSIONS]
    saved = {"entries": {str(s): common(s) for s in SIZES}, "rates": {}, "runs": []}

    def run(condition, value, version, rates):
        memory, cores, connections, pipeline = CONDITIONS[condition]
        n = common(value)
        traffic = dict(keys=n * 5 // 4, value=value, connections=connections, pipeline=pipeline)
        with Server(version, n, value, memory, cores) as s:
            must(load("preload", s.port, keys=n * 5 // 4, value=value))
            must(load("run", s.port, seconds=secs(3), **traffic))
            got = {"condition": condition, "value": value, "version": version, "top": measured(s, seconds=secs(3), **traffic)}
            got["paced"] = {str(share): measured(s, seconds=secs(4), rate=rate, seed=3 + i, **traffic) for i, (share, rate) in enumerate(rates.items())}
            return got

    # The same fixed rates for every version: shares of the slowest version's top speed.
    for condition, value in sorted({j[:2] for j in jobs}):
        slowest = min(retried(f"speed, {condition}, {value} bytes, {v}", lambda: run(condition, value, v, {}))["top"]["per_second"] for v in VERSIONS)
        # A fixed rate keeps one request in flight per connection, so it says nothing about "16 in flight".
        shares = [0.25, 0.5, 0.75, 0.9] if (condition, value) == ("base", 16) else [] if condition == "16 in flight" else [0.5]
        saved["rates"][f"{condition} {value}"] = {str(s): round(slowest * s) for s in shares}
        log("slowest top speed", condition, value, round(slowest))
    for repeat in range(repeats):
        random.Random(repeat).shuffle(jobs)
        for condition, value, version in jobs:
            rates = saved["rates"][f"{condition} {value}"]
            saved["runs"].append(retried(f"speed, {condition}, {value} bytes, {version}", lambda: run(condition, value, version, rates)))
        log("speed: repeat", repeat + 1, "of", repeats)
    return saved


def hits_stage():
    """The same traffic for every version, each filled as far as it can go."""
    saved = {}
    for value in SIZES:
        keys = 2 * max(results["capacity"][v][str(value)]["entries"] for v in VERSIONS)
        for version in VERSIONS:
            n = int(results["capacity"][version][str(value)]["entries"] * 0.95)

            def run():
                with Server(version, n, value) as s:
                    traffic = dict(keys=keys, value=value, pipeline=4, fill_misses=True)
                    must(load("preload", s.port, keys=n, value=value))
                    must(load("run", s.port, seconds=secs(8), **traffic))
                    got = must(load("run", s.port, seconds=secs(3), seed=2, **traffic))
                    return {"entries": s.entries(), "hit_rate": got["hits"] / got["gets"], "keys": keys}

            saved.setdefault(version, {})[str(value)] = retried(f"hit rate, {value} bytes, {version}", run)
        log("hit rate", value)
    return saved


def collectors_stage(repeats):
    """A larger store, 800,000 small entries in 512 MB, because longer pauses need more to look through.
    Every request is a SET, for 50 seconds, so that every collector has to collect more than once."""
    saved, n = [], 800_000
    setups = {"C++ standard": None, **{f"Java, {name}": ["-Xmx300m", NEW_BEST, f"-XX:+Use{flag}GC"] for name, flag in
              [("serial", "Serial"), ("parallel", "Parallel"), ("G1", "G1"), ("Shenandoah", "Shenandoah"), ("ZGC", "Z")]}}
    for repeat in range(min(repeats, 3)):
        for name, java in setups.items():
            traffic = dict(keys=n * 5 // 4, value=16, gets=0)
            try:
                with Server("Java standard" if java else "C++ standard", n, 16, 512, java=java or ()) as s:
                    must(load("preload", s.port, keys=n * 5 // 4, value=16))
                    must(load("run", s.port, seconds=secs(4), **traffic))
                    saved.append({"setup": name, **measured(s, seconds=secs(50), rate=70_000, **traffic)})
            except RuntimeError as e:
                saved.append({"setup": name, "failed": str(e)})
        log("collectors: repeat", repeat + 1)
    return saved


def startup_stage():
    """From launch to the first reply, as plain processes. Docker's own start-up time would hide the difference."""
    saved = {v: [] for v in FOUR}
    for _ in range(3 if quick else 20):
        for version in FOUR:
            language, kind = VERSIONS[version]
            store = ["7720", kind, "1000000"] + (["10000", "10000", "64"] if kind == "tuned" else [])
            command = ["build/server"] if language == "cpp" else ["java", "-XX:-UsePerfData", "-cp", "build/java", "kv.Server"]
            start = time.perf_counter()
            process = subprocess.Popen(["taskset", "-c", SERVER_CORES, *command, *store], cwd=ROOT, stdout=subprocess.DEVNULL)
            while True:
                try:
                    with socket.create_connection(("127.0.0.1", 7720)) as s:
                        s.sendall(b"GET a\n")
                        assert s.recv(100) == b"NOT_FOUND\n"
                    break
                except ConnectionRefusedError:
                    time.sleep(0.0002)
            saved[version].append((time.perf_counter() - start) * 1000)
            process.kill()
            process.wait()
    return saved


def warmup_stage():
    """Speed in each tenth of a second after the server starts."""
    saved = {v: [] for v in FOUR}
    for _ in range(1 if quick else 5):
        for version in FOUR:
            with Server(version, 20_000, 16, 512) as s:
                got = must(load("run", s.port, keys=20_000, value=16, seconds=6, series=100, fill_misses=True))
                saved[version].append([count * 10 for count in got["series"]])
    return saved


def syscalls_stage():
    saved = {}
    for version in FOUR:
        with Server(version, 20_000, 16, 512) as s:
            must(load("run", s.port, keys=20_000, value=16, seconds=secs(2)))
            watcher = subprocess.Popen(["strace", "-c", "-f", "-p", str(s.pid)], stderr=subprocess.PIPE, text=True)
            time.sleep(0.5)
            got = must(load("run", s.port, keys=20_000, value=16, seconds=2, seed=2))
            watcher.send_signal(signal.SIGINT)
            lines = [line.split() for line in watcher.communicate()[1].splitlines()]
            calls = {w[-1]: int(w[3]) for w in lines if len(w) in (5, 6) and w[0][0].isdigit() and w[-1] != "total"}
            saved[version] = {name: count / got["replies"] for name, count in sorted(calls.items(), key=lambda c: -c[1])}
    return saved


def memory_stage():
    """Where the memory goes, from Java's own accounting, and what each request allocates in C++."""
    n, saved = common(16), {"entries": common(16), "java": {}, "cpp": {}}
    traffic = dict(keys=n * 5 // 4, value=16)
    for version in ["Java standard", "Java tuned", "Java standard, set up for 64 MB", "Java tuned, set up for 64 MB"]:
        flags = results["capacity"][version]["16"]["java"] or ["-XX:+UseSerialGC", "-Xmx32m"]  # what Java picks at 64 MB
        with Server(version, n, 16, 512, java=[*flags, "-XX:NativeMemoryTracking=summary", "-XX:+UnlockDiagnosticVMOptions",
                                              "-XX:+PrintNMTStatistics", "-XX:+PrintCompilation"]) as s:
            must(load("preload", s.port, keys=n * 5 // 4, value=16))
            must(load("run", s.port, seconds=secs(5), **traffic))
            seen = len(s.gc_log())
            got = must(load("run", s.port, seconds=secs(5), pipeline=16, seed=2, **traffic))  # enough requests for many collections
            gc = read_gc(s.gc_log()[seen:], got["seconds"], got["replies"])
            s.stop()
            text = s.logs()
        parts = {name.strip(): int(kb) for name, kb in re.findall(r"-\s+([A-Z][\w ]+?) \(reserved=\d+KB, committed=(\d+)KB", text)}
        if not parts:
            parts = {name.strip(): int(b) // 1024 for name, b in re.findall(r"-\s+([A-Z][\w ]+?) \(reserved=\d+, committed=(\d+)", text)}
        saved["java"][version] = {"gc": gc, "committed_kb": parts, "methods_compiled": len(re.findall(r"^\s*\d+\s+\d+ .*::", text, re.M))}
    for version in FOUR[:2]:
        with Server(version, n, 16, 64, cpp="server_counting") as s:
            must(load("preload", s.port, keys=n * 5 // 4, value=16))
            must(load("run", s.port, seconds=secs(2), **traffic))

            def allocated():
                os.kill(s.pid, signal.SIGUSR1)
                time.sleep(0.3)
                return int(re.findall(r"allocated (\d+)", s.logs())[-1])

            before = allocated()
            got = must(load("run", s.port, seconds=secs(3), seed=2, **traffic))
            saved["cpp"][version] = {"allocated_per_request": (allocated() - before) / got["replies"]}
    return saved


def growth_stage():
    """Process memory over time, with values of mixed sizes being replaced and evicted all the while."""
    budget, saved = 60 << 20, {}
    shape = (budget, int(budget * 1.5 / 252), 150_000, 256)
    for version in FOUR:
        java = ["-Xmx300m"] if version.startswith("Java") else []  # the default is too small for the tuned store's block
        with Server(version, 0, 0, 512, java=java, shape=shape) as s:
            must(load("preload", s.port, keys=160_000, value="mixed"))
            points = []
            for i in range(5 if quick else 20):
                got = must(load("run", s.port, keys=160_000, value="mixed", seconds=2, pipeline=8, seed=i + 1))
                shot = s.snapshot()
                points.append({"replies": got["replies"], "resident": shot["resident"], "entries": s.entries()})
            saved[version] = points
        log("growth", version)
    return saved


def idle_stage():
    saved = {}
    for version in VERSIONS:
        with Server(version, 1_000, 16) as s:
            time.sleep(1.5)
            shot = s.snapshot()
            saved[version] = {"resident": shot["resident"], "cgroup": shot["cgroup"]}
    return saved


def effort_stage():
    def code_lines(path):
        text = re.sub(r"/\*.*?\*/", "", open(os.path.join(ROOT, path)).read(), flags=re.S)
        return sum(1 for line in text.splitlines() if line.strip() and not line.strip().startswith("//"))

    def seconds(command):
        took = []
        for _ in range(3):
            start = time.perf_counter()
            subprocess.run(command, cwd=ROOT, shell=True, check=True)
            took.append(time.perf_counter() - start)
        return statistics.median(took)

    sources = {"cpp": {"Standard store": "cpp/standard_store.hpp", "Tuned store": "cpp/tuned_store.hpp", "Protocol": "cpp/protocol.hpp", "Server": "cpp/server.cpp"},
               "java": {"Standard store": "java/kv/StandardStore.java", "Tuned store": "java/kv/TunedStore.java", "Protocol": "java/kv/Protocol.java", "Server": "java/kv/Server.java"}}
    return {"lines": {lang: {name: code_lines(path) for name, path in files.items()} for lang, files in sources.items()},
            "build_seconds": {"cpp": seconds("c++ -std=c++20 -O2 cpp/server.cpp -o /tmp/server"),
                              "java": seconds("javac -d /tmp/classes java/kv/Server.java -sourcepath java")},
            "ship_bytes": {"cpp": int(os.environ.get("SHIP_CPP_BYTES", 0)), "java": int(os.environ.get("SHIP_JAVA_BYTES", 0))}}


def machine():
    cpu = re.search(r"model name\s*:\s*(.*)", open("/proc/cpuinfo").read())
    java = subprocess.run(["java", "-version"], capture_output=True, text=True).stderr
    gcc = subprocess.run(["c++", "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    version = json.loads(docker("GET", "/version"))
    return {"cpu": cpu.group(1) if cpu else os.uname().machine, "cores": os.cpu_count(), "kernel": os.uname().release,
            "docker": version["Version"], "java": re.search(r'version "(.*?)"', java).group(1), "gcc": gcc,
            "date": time.strftime("%Y-%m-%d", time.gmtime())}


def main():
    global quick, results
    options = argparse.ArgumentParser()
    options.add_argument("--stages")
    options.add_argument("--repeats", type=int, default=5)
    options.add_argument("--quick", action="store_true")
    options = options.parse_args()
    quick, repeats = options.quick, 1 if options.quick else options.repeats
    if len(CPUS) < 4:
        raise SystemExit("this needs four CPU cores: two for the server and two for the load client")
    if os.path.exists(OUT):
        results = json.load(open(OUT))
    stages = {"effort": effort_stage, "startup": startup_stage, "warmup": warmup_stage, "syscalls": syscalls_stage,
              "capacity": capacity_stage, "idle": idle_stage, "memory": memory_stage, "growth": growth_stage,
              "hits": hits_stage, "collectors": lambda: collectors_stage(repeats), "speed": lambda: speed_stage(repeats)}
    wanted = options.stages.split(",") if options.stages else [s for s in stages if s not in results]
    if "speed" in wanted:
        results["failures"] = [f for f in results.get("failures", []) if not f[0].startswith("speed")]
    for name in wanted:
        log("starting", name)
        results[name] = stages[name]()
        results["machine"] = {**machine(), "quick": quick, "repeats": repeats}
        with open(OUT + ".new", "w") as f:
            json.dump(results, f, indent=1)
        os.replace(OUT + ".new", OUT)
    log("done")


if __name__ == "__main__":
    main()
