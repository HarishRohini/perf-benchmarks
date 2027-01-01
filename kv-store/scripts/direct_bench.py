"""Runs the direct benchmark for every store, one program at a time, and writes results/direct.csv and direct.md.

Options: --repeats N (default 5), --cores LIST (default: the last two), --quick (one short repeat, for a trial).
"""
import argparse
import csv
import os
import platform
import random
import re
import statistics
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAVA = os.path.join(os.environ["JAVA_HOME"], "bin", "java") if os.environ.get("JAVA_HOME") else "java"
CPP = [os.path.join(ROOT, "build", "direct_bench")]
JAVA_BENCH = ["-cp", os.path.join(ROOT, "build", "java"), "kv.DirectBench"]
SETTINGS = {
    "C++": CPP,
    "Java, default settings": [JAVA, *JAVA_BENCH],
    "Java, serial collector": [JAVA, "-XX:+UseSerialGC", "-XX:+UseCompactObjectHeaders", *JAVA_BENCH],
    "Java, parallel collector": [JAVA, "-XX:+UseParallelGC", "-XX:+UseCompactObjectHeaders", *JAVA_BENCH],
}
SHAPES = [(1_000, 16), (10_000, 16), (100_000, 16), (1_000_000, 16), (10_000, 1024), (10_000, 10_240)]
KINDS = ["standard", "tuned"]
STEPS = {"get_found": "GET, found", "get_missing": "GET, missing", "set_replace": "SET, replace",
         "set_new": "SET, new", "set_evict": "SET, evicting", "del": "DEL", "all": "**Average**",
         "cpu": "CPU time, all threads"}


def run(command, cores):
    done = subprocess.run(["taskset", "-c", cores, *map(str, command)], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"failed: {command}\n{done.stdout}{done.stderr}")
    return dict(line.split() for line in done.stdout.splitlines())


def size(value, joiner=" "):
    return f"{value}{joiner}byte{'s' if joiner == ' ' else ''}" if value < 1024 else f"{value // 1024} KB"


def table(header, rows):
    return "\n".join("| " + " | ".join(map(str, r)) + " |" for r in [header, ["---"] * len(header), *rows]) + "\n"


def machine():
    cpuinfo = open("/proc/cpuinfo").read()
    cpu = re.search(r"model name\s*:\s*(.*)", cpuinfo)
    java = subprocess.run([JAVA, "-version"], capture_output=True, text=True).stderr
    gcc = subprocess.run(["c++", "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    return [f"- **CPU:** {cpu.group(1) if cpu else platform.machine()}, {os.cpu_count()} cores visible",
            f"- **Java:** {re.search('version .(.*?).[ \\n]', java).group(1)}", f"- **C++ compiler:** {gcc}, with `-O2`",
            f"- **Date:** {time.strftime('%Y-%m-%d', time.gmtime())}"]


def main():
    cpus = sorted(os.sched_getaffinity(0))
    options = argparse.ArgumentParser()
    options.add_argument("--repeats", type=int, default=5)
    options.add_argument("--cores", default=",".join(map(str, cpus[-2:])))
    options.add_argument("--quick", action="store_true")
    options = options.parse_args()
    repeats, seconds = (1, [0.3, 0.3]) if options.quick else (options.repeats, [1.5, 1.0])

    times, inputs = {}, {}
    jobs = [(s, k, shape) for s in SETTINGS for k in KINDS for shape in SHAPES]
    for repeat in range(repeats):
        random.Random(repeat).shuffle(jobs)
        for setting, kind, shape in jobs:
            got = run([*SETTINGS[setting], "time", kind, *shape, *seconds], options.cores)
            if inputs.setdefault(shape, got["input"]) != got.pop("input"):
                raise SystemExit("the two languages used different keys or values")
            for step, ns in got.items():
                times.setdefault((setting, kind, shape, step), []).append(float(ns))
        print(f"repeat {repeat + 1} of {repeats} done", flush=True)

    memory = {}
    for shape in [(100_000, 16), (10_000, 1024), (10_000, 10_240)]:
        for kind in KINDS:
            memory["C++", kind, shape] = run([*CPP, "memory", kind, *shape], options.cores)
            for name, extra in [("Java", []), ("Java, compact headers", ["-XX:+UseCompactObjectHeaders"])]:
                memory[name, kind, shape] = run([JAVA, "-XX:+UseSerialGC", "-XX:MarkSweepDeadRatio=0", *extra, *JAVA_BENCH, "memory", kind, *shape], options.cores)
    memory = {key: float(got["bytes_per_entry"]) for key, got in memory.items()}

    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    with open(os.path.join(ROOT, "results", "direct.csv"), "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["settings", "store", "entries", "value_bytes", "measure", "median", "lowest", "highest", "repeats"])
        for (setting, kind, shape, step), ns in sorted(times.items()):
            out.writerow([setting, kind, *shape, step + "_ns", round(statistics.median(ns), 2), min(ns), max(ns), len(ns)])
        for (name, kind, shape), held in sorted(memory.items()):
            out.writerow([name, kind, *shape, "bytes_per_entry", held, held, held, 1])

    def cell(setting, kind, shape, step):
        ns = times[setting, kind, shape, step]
        return f"{statistics.median(ns):,.0f} ({min(ns):,.0f}–{max(ns):,.0f})"

    columns = [(s, k) for k in KINDS for s in ["C++", "Java, default settings"]]
    names = [f"{s.split(',')[0]} {k}" for s, k in columns]
    text = ["# Direct benchmark: results\n",
            "Generated by `scripts/direct_bench.py`. Each store is called directly, with no network and no memory limit. "
            f"Times are nanoseconds per operation: the middle of {repeats} runs, with the lowest and highest in brackets. "
            "Lower is better. Keys are 16 bytes. The tuned stores use the slot size that fits each value size.\n", *machine(), f"- **Cores used:** {options.cores}\n",
            "## Average of the six operations, as the store grows\n", "16-byte values, Java on its default settings.\n",
            table(["Entries", *names], [[f"{s[0]:,}", *(cell(*c, s, "all") for c in columns)] for s in SHAPES if s[1] == 16])]
    for shape in [(100_000, 16), (10_000, 1024), (10_000, 10_240)]:
        text += [f"## Each operation: {size(shape[1], "-")} values, {shape[0]:,} entries\n",
                 table(["Operation", *names], [[label, *(cell(*c, shape, step) for c in columns)] for step, label in STEPS.items()])]
    text += ["## Java's garbage collectors\n",
             "Average of the six operations. The serial and parallel runs also use compact object headers.\n",
             table(["Entries", "Value", "Store", "Default (G1)", "Serial", "Parallel"],
                   [[f"{s[0]:,}", size(s[1]), k, *(cell(j, k, s, "all") for j in list(SETTINGS)[1:])] for s in SHAPES for k in KINDS]),
             "## Memory per entry\n",
             "Bytes the store takes for each entry, including the key and the value but not the JVM itself.\n",
             table(["Value", "Key + value", "Store", "C++", "Java", "Java, compact headers"],
                   [[size(s[1]), f"{s[1] + 16:,}", k, *(f"{memory[n, k, s]:,.0f}" for n in ["C++", "Java", "Java, compact headers"])]
                    for s in [(100_000, 16), (10_000, 1024), (10_000, 10_240)] for k in KINDS])]
    with open(os.path.join(ROOT, "results", "direct.md"), "w") as f:
        f.write("\n".join(text))


if __name__ == "__main__":
    main()
