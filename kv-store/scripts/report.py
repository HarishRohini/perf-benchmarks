"""Turns results/tcp.json into results/tcp.md and the charts beside it. Needs only Python.

Middle results are medians. "a (b to c)" gives the median, then the lowest and highest of the repeats.
"""
import json
import os
import statistics
from html import escape

RESULTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "results")
VERSIONS = ["C++ standard", "Java standard", "Java standard, set up for 64 MB", "C++ tuned", "Java tuned", "Java tuned, set up for 64 MB"]
FOUR = ["C++ standard", "Java standard", "C++ tuned", "Java tuned"]
SIZES = {"16": "16 bytes", "1024": "1 KB", "10240": "10 KB"}
CONDITIONS = {"base": "Base case", "512 MB": "512 MB instead of 64", "1 core": "1 core instead of 2",
              "1 connection": "1 connection instead of 50", "16 in flight": "16 requests in flight per connection"}
PACED = {c: name for c, name in CONDITIONS.items() if c != "16 in flight"}
CPP, JAVA = "#257de0", "#f47230"  # the first two slots of a palette checked for colour blindness
THIRD = "#00b894"
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
FONT = 'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif"'


def num(x, digits=0):
    return f"{x:,.{digits}f}"


def smart(x):
    return num(x, 0 if x >= 100 else 1 if x >= 10 else 2)


def mb(x):
    return num(x / (1 << 20), 1)


def spread(xs, fmt=smart):
    xs = sorted(xs)
    middle = fmt(statistics.median(xs))
    return middle if len(xs) == 1 else f"{middle} ({fmt(xs[0])} to {fmt(xs[-1])})"


def table(head, rows):
    lines = ["| " + " | ".join(head) + " |", "|---" * len(head) + "|"]
    return "\n".join(lines + ["| " + " | ".join(map(str, row)) + " |" for row in rows]) + "\n"


# --- Charts ---

class Svg:
    def __init__(self, width, height, title, note):
        self.width, self.height = width, height
        self.parts = [f'<rect width="{width}" height="{height}" fill="#ffffff"/>']
        self.text(24, 34, title, size=18, weight=600)
        self.text(24, 56, note, fill=MUTED)
        self.title = title

    def text(self, x, y, words, size=13, fill=INK, anchor="start", weight=400):
        self.parts.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" font-weight="{weight}">{escape(words)}</text>')

    def line(self, x1, y1, x2, y2, stroke=GRID):
        self.parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="1"/>')

    def bar(self, x, y, w, h, fill, round_end=True):
        r = min(4, w / 2) if round_end else 0
        self.parts.append(f'<path d="M{x:.1f} {y:.1f}h{w - r:.1f}' + (f'a{r} {r} 0 0 1 {r} {r}v{h - 2 * r:.1f}a{r} {r} 0 0 1 -{r} {r}' if r else f'v{h}') + f'H{x:.1f}z" fill="{fill}"/>')

    def legend(self, x, y, items):
        for name, color in items:
            self.parts.append(f'<rect x="{x}" y="{y - 10}" width="12" height="12" rx="3" fill="{color}"/>')
            self.text(x + 18, y, name)
            x += 18 + 7.2 * len(name) + 24

    def save(self, name):
        with open(os.path.join(RESULTS, name), "w") as f:
            f.write(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" width="{self.width}" height="{self.height}" role="img" aria-label="{escape(self.title)}" {FONT}>\n' + "\n".join(self.parts) + "\n</svg>\n")


def color_of(version):
    return CPP if version.startswith("C++") else JAVA


def bar_panels(file, title, note, panels, versions, fmt):
    """One panel per entry of `panels`, each on its own scale, with a labelled bar for every version."""
    row, label, gap = 30, 222, 34
    panel = (960 - label - 24 - gap * (len(panels) - 1)) / len(panels)
    svg = Svg(960, 128 + row * len(versions) + 16, title, note)
    svg.legend(24, 84, [("C++", CPP), ("Java", JAVA)])
    for i, version in enumerate(versions):
        svg.text(label - 10, 138 + row * i, version, anchor="end")
    for p, (name, values) in enumerate(panels.items()):
        x = label + p * (panel + gap)
        svg.text(x, 112, name, weight=600)
        top = max(v for v in values.values() if v is not None)
        svg.line(x, 120, x, 120 + row * len(versions))
        for i, version in enumerate(versions):
            v = values[version]
            if v is None:
                continue
            w = max(1, v / top * (panel - 62))
            svg.bar(x, 124 + row * i, w, 20, color_of(version))
            svg.text(x + w + 6, 138 + row * i, fmt(v), size=12)
    svg.save(file)


def stacked_bars(file, title, note, rows, parts):
    label, row = 222, 30
    svg = Svg(960, 112 + row * len(rows) + 16, title, note)
    svg.legend(24, 84, parts)
    top = max(sum(v) for v in rows.values())
    svg.line(label, 102, label, 102 + row * len(rows))
    for i, (name, values) in enumerate(rows.items()):
        y, x = 106 + row * i, label
        svg.text(label - 10, y + 14, name, anchor="end")
        shown = [(v / top * (960 - label - 90), c) for v, (_, c) in zip(values, parts)]
        shown = [(w, c) for w, c in shown if w >= 1]
        for j, (w, color) in enumerate(shown):
            last = j == len(shown) - 1
            svg.bar(x, y, w if last else max(1, w - 2), 20, color, round_end=last)
            x += w
        svg.text(x + 6, y + 14, smart(sum(values)), size=12)
    svg.save(file)


def warmup_chart(file, runs):
    svg = Svg(960, 380, "Speed in the first six seconds", "Thousands of requests per second, in each tenth of a second after the server starts. Average of the repeats.")
    svg.legend(24, 84, [("C++", CPP), ("Java", JAVA)])
    lines = {v: [statistics.mean(col) for col in zip(*r)] for v, r in runs.items()}
    top = (int(max(map(max, lines.values())) / 50_000) + 1) * 50_000
    for p, kind in enumerate(["standard", "tuned"]):
        x0, width, y0, height = 64 + p * 460, 410, 340, 210
        svg.text(x0, 112, f"{kind.capitalize()} stores", weight=600)
        for k in range(0, top + 1, 50_000):
            y = y0 - k / top * height
            svg.line(x0, y, x0 + width, y)
            svg.text(x0 - 8, y + 4, str(k // 1000), size=12, fill=MUTED, anchor="end")
        for s in range(7):
            svg.text(x0 + s / 6 * width, y0 + 20, f"{s} s" if s else "0", size=12, fill=MUTED, anchor="middle")
        for language, color in (("C++", CPP), ("Java", JAVA)):
            points = lines[f"{language} {kind}"]
            path = " ".join(f"{x0 + (i + 1) / len(points) * width:.1f},{y0 - v / top * height:.1f}" for i, v in enumerate(points))
            svg.parts.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
    svg.save(file)


# --- The report ---

def main():
    with open(os.path.join(RESULTS, "tcp.json")) as f:
        r = json.load(f)
    speed, capacity, m = r["speed"], r["capacity"], r["machine"]
    out = ["# Results over TCP, in 64 MB\n",
           "Made by `scripts/report.py` from [`tcp.json`](tcp.json), which holds every number. The [README](../README.md) explains what they mean.\n",
           f"Measured on {m['date']}: {m['cpu']}, {m['cores']} cores, Linux {m['kernel']}, Docker {m['docker']}, Java {m['java']}, GCC {m['gcc'].split()[-1]}. "
           f"The server has two cores and the load client the other two. {m['repeats']} repeats in shuffled order.\n",
           "Where a cell shows a range, it is the median, then the lowest and highest repeat. This is a shared cloud machine, so treat results whose ranges overlap as ties.\n"]
    if m["quick"]:
        out.append("**These come from a short trial run, not the full benchmark.**\n")

    def runs(condition, value, version):
        return [x for x in speed["runs"] if (x["condition"], str(x["value"]), x["version"]) == (condition, str(value), version)]

    def cells(condition, value, get, fmt=smart, versions=VERSIONS):
        return [spread([get(x) for x in runs(condition, value, v)], fmt) for v in versions]

    def middle(condition, value, version, get):
        return statistics.median(get(x) for x in runs(condition, value, version))

    def paced(x, share="0.5"):
        return x["paced"][share]

    def by_version(get_rows):
        return [[v, *get_rows(v)] for v in VERSIONS]

    out += ["## Entries held in 64 MB\n",
            "The most entries each version kept while answering at no less than half its normal speed.\n",
            table(["Version", *SIZES.values()], by_version(lambda v: [num(capacity[v][s]["entries"]) for s in SIZES])),
            "![Entries held](entries.svg)\n",
            "What happened just above the limit, and the Java settings that held the most:\n",
            table(["Version", "Value size", "Just above the limit", "Java settings"],
                  [[v, SIZES[s], (capacity[v][s]["above_it"] or ["-"])[0], f"`{' '.join(capacity[v][s]['java'])}`" if capacity[v][s]["java"] else "Java's own choice" if "Java" in v else "-"]
                   for v in VERSIONS for s in SIZES]),
            "### Hit rate\n",
            "Identical traffic over more keys than any version can hold. Each version is filled to 95% of its limit, and a key that is not found is then stored.\n",
            table(["Version", *SIZES.values()], by_version(lambda v: [f"{r['hits'][v][s]['hit_rate']:.1%}" for s in SIZES]))]
    bar_panels("entries.svg", "Entries held in 64 MB", "More is better. Each panel has its own scale.",
               {f"{name.replace(' bytes', '-byte')} values": {v: capacity[v][s]["entries"] for v in VERSIONS} for s, name in SIZES.items()}, VERSIONS, num)

    counts = ", ".join(f"{num(speed['entries'][s])} entries of {name}" for s, name in SIZES.items())
    out += ["## Speed\n", f"Every version holds the same number of entries here: {counts}.\n", "### Most requests per second\n",
            table(["Version", *SIZES.values()], by_version(lambda v: [cells("base", s, lambda x: x["top"]["per_second"], num, [v])[0] for s in SIZES])),
            "### Response times\n",
            "In microseconds, at a fixed rate that is the same for every version: half the top speed of the slowest one.\n"]
    percentiles = ["p50", "p90", "p99", "p99.9", "p99.99", "max"]
    for s, name in SIZES.items():
        out += [f"**{name}, {num(speed['rates'][f'base {s}']['0.5'])} requests per second**\n",
                table(["Version", *percentiles], by_version(lambda v: [cells("base", s, lambda x: paced(x)["us"][p], versions=[v])[0] for p in percentiles]))]
    out.append("![Response times](response-times.svg)\n")
    bar_panels("response-times.svg", "Response times with 16-byte values, in microseconds",
               f"Lower is better. {num(speed['rates']['base 16']['0.5'])} requests per second, in 64 MB. Each panel has its own scale.",
               {words: {v: middle("base", 16, v, lambda x: paced(x)["us"][p]) for v in VERSIONS} for p, words in
                [("p50", "Typical (p50)"), ("p99", "Slowest 1% (p99)"), ("p99.9", "Slowest 0.1% (p99.9)")]}, VERSIONS, smart)
    rates = speed["rates"]["base 16"]
    out += ["### As load rises\n", "p99.9 in microseconds, 16-byte values.\n",
            table(["Version", *[f"{num(rate)}/s" for rate in rates.values()]],
                  by_version(lambda v: [cells("base", 16, lambda x: paced(x, share)["us"]["p99.9"], versions=[v])[0] for share in rates])),
            "### Changing one thing at a time\n", "16-byte values. Most requests per second:\n",
            table(["Version", *CONDITIONS.values()], by_version(lambda v: [cells(c, 16, lambda x: x["top"]["per_second"], num, [v])[0] for c in CONDITIONS])),
            "p99.9 in microseconds, at half the slowest version's top speed in that column:\n",
            table(["Version", *[f"{name}, {num(speed['rates'][f'{c} 16']['0.5'])}/s" for c, name in PACED.items()]],
                  by_version(lambda v: [cells(c, 16, lambda x: paced(x)["us"]["p99.9"], versions=[v])[0] for c in PACED])),
            "### Startup and warm-up\n", "Milliseconds from launch to the first correct reply, outside Docker:\n",
            table(FOUR, [[spread(r["startup"][v]) for v in FOUR]]), "![Warm-up](warm-up.svg)\n"]
    warmup_chart("warm-up.svg", r["warmup"])

    jobs = ["serving", "collecting", "compiling", "other"]
    out += ["## CPU\n", "At the fixed rates above, in 64 MB. CPU time per request, in microseconds:\n",
            table(["Version", *SIZES.values()], by_version(lambda v: [cells("base", s, lambda x: paced(x)["cpu_us"], versions=[v])[0] for s in SIZES])),
            "With 16-byte values, by who used it. The program's own share and the operating system's share add up to about the total, and so do the four jobs. Each cell is its own middle result, so the sums are not exact:\n",
            table(["Version", "Own code", "Operating system", "Serving requests", "Collecting garbage", "Compiling", "Other threads", "Cores used", "Context switches per 1,000 requests"],
                  by_version(lambda v: [smart(middle("base", 16, v, get)) for get in
                                        [lambda x: paced(x)["user_us"], lambda x: paced(x)["system_us"],
                                         *[lambda x, j=j: paced(x)["jobs_us"].get(j, 0) for j in jobs],
                                         lambda x: paced(x)["cores"], lambda x: paced(x)["switches_per_1000"]]])),
            "![CPU by job](cpu.svg)\n", "System calls per request, counted in a separate run with 512 MB:\n"]
    stacked_bars("cpu.svg", "CPU time per request with 16-byte values, in microseconds",
                 f"Lower is better. {num(rates['0.5'])} requests per second, in 64 MB.",
                 {v: [middle("base", 16, v, lambda x: paced(x)["jobs_us"].get("serving", 0)), middle("base", 16, v, lambda x: paced(x)["jobs_us"].get("collecting", 0)),
                      middle("base", 16, v, lambda x: paced(x)["jobs_us"].get("compiling", 0) + paced(x)["jobs_us"].get("other", 0))] for v in VERSIONS},
                 [("Serving requests", CPP), ("Collecting garbage", JAVA), ("Compiling and other", THIRD)])
    out.append(table(["Version", "Total", "The most used"], [[v, smart(sum(c.values())), ", ".join(f"`{n}` {smart(k)}" for n, k in list(c.items())[:3])] for v, c in r["syscalls"].items()]))

    growth = r["growth"]
    out += ["## Memory\n", "In MB. Idle is a server with no entries. The others are at the fixed rates above. Java's figures can pass 64 MB because they include program files that the system shares and does not charge to the container. Docker's count is what the limit applies to.\n",
            table(["Version", "Idle", *[f"{name}: in use" for name in SIZES.values()], "16 bytes: peak", "16 bytes: Docker's peak count"],
                  by_version(lambda v: [mb(r["idle"][v]["resident"]), *[mb(middle("base", s, v, lambda x: paced(x)["resident"])) for s in SIZES],
                                        mb(middle("base", 16, v, lambda x: paced(x)["resident_peak"])), mb(middle("base", 16, v, lambda x: paced(x)["cgroup_peak"] or 0))])),
            f"Where Java's memory goes with {num(r['memory']['entries'])} small entries, in MB, by its own accounting. Java may hold less in memory than it has set aside:\n"]
    names = ["Java Heap", "Class", "Metaspace", "Code", "GC", "Compiler", "Thread", "Symbol"]
    java = r["memory"]["java"]
    out.append(table(["Version", *names, "Everything else", "Methods compiled"],
                     [[v, *[num(d["committed_kb"].get(n, 0) / 1024, 1) for n in names],
                       num(sum(k for n, k in d["committed_kb"].items() if n not in names) / 1024, 1), num(d["methods_compiled"])] for v, d in java.items()]))
    out += ["Bytes allocated per request, 16-byte values:\n",
            table(["Version", "Bytes"], [[v, smart(d["allocated_per_request"])] for v, d in r["memory"]["cpp"].items()] +
                  [[v, smart(d["gc"]["allocated_per_request"])] for v, d in r["memory"]["java"].items()]),
            "Memory over time while values of 16 bytes to 4 KB replace each other, in MB, with 512 MB allowed and 60 MB of data:\n",
            table(["Version", "At the start", "Halfway", "At the end", "Requests"],
                  [[v, mb(p[0]["resident"]), mb(p[len(p) // 2]["resident"]), mb(p[-1]["resident"]), num(sum(x["replies"] for x in p))] for v, p in growth.items()]),
            "Page faults that had to read from disk, per run, 16-byte values:\n",
            table(["Version", "Page faults"], by_version(lambda v: cells("base", 16, lambda x: paced(x)["major_faults"], num, [v])))]

    def gc_cells(get_gc):
        return [smart(statistics.median(g[k] for g in get_gc)) for k in ("pauses", "total_ms", "p99_ms", "longest_ms")] + [f"{statistics.median(g['share'] for g in get_gc):.1%}"]

    javas = [v for v in VERSIONS if "Java" in v]
    setups = list(dict.fromkeys(x["setup"] for x in r["collectors"]))
    done = {s: [x for x in r["collectors"] if x["setup"] == s and "failed" not in x] for s in setups}
    out += ["## Java's pauses\n", "In 64 MB at full speed, for each run of 3 seconds. Times in milliseconds:\n",
            table(["Version", "Value size", "Pauses", "Total", "p99", "Longest", "Share of time paused"], [[v, SIZES[s], *gc_cells([x["top"]["gc"] for x in runs("base", s, v)])] for v in javas for s in SIZES]),
            "### Which collector?\n", "A bigger test for Java's garbage collectors: 800,000 small entries in the standard store, with 512 MB and a 300 MB heap, at 70,000 SETs per second for 50 seconds. Response times in microseconds:\n",
            table(["Setup", "p50", "p99", "p99.9", "Worst", "CPU per request", "Memory in use, MB", "Collections", "Longest pause, ms"],
                  [[s, *([spread([x["us"][p] for x in done[s]]) for p in ("p50", "p99", "p99.9", "max")] + [smart(statistics.median(x["cpu_us"] for x in done[s])),
                         mb(statistics.median(x["resident"] for x in done[s])), num(statistics.median(x["gc"]["collections"] for x in done[s])) if "Java" in s else "-", smart(statistics.median(x["gc"]["longest_ms"] for x in done[s])) if "Java" in s else "-"]
                         if done[s] else ["failed"] * 8)] for s in setups])]
    e = r["effort"]
    out += ["## Size and effort\n",
            table(["", "C++", "Java"], [
                ["Smallest image that runs the server", *[mb(e["ship_bytes"][l]) + " MB" for l in ("cpp", "java")]],
                ["Time to compile the server", *[num(e["build_seconds"][l], 1) + " s" for l in ("cpp", "java")]],
                *[[f"Lines of code: {part.lower()}", *[e["lines"][l][part] for l in ("cpp", "java")]] for part in e["lines"]["cpp"]]]),
            "## Checks\n", f"The load client checked every reply in these tables. Wrong or missing replies: {sum(x['wrong'] + x['missing'] for run in speed['runs'] for x in [run['top'], *run['paced'].values()])} "
            f"of {num(sum(x['replies'] for run in speed['runs'] for x in [run['top'], *run['paced'].values()]))}.\n"]
    failures = r.get("failures", [])
    out.append("Servers that died during a timed run, which was then repeated: " + ("none.\n" if not failures else "\n"))
    out += [f"- {what}" for what, _ in failures]
    with open(os.path.join(RESULTS, "tcp.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out))


if __name__ == "__main__":
    main()
