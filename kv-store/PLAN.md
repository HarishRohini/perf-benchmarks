# Key-value store: C++ vs Java

The same in-memory key-value store, written in C++20 and Java 25, and compared on speed, CPU and memory while limited to 64 MB.

**Status:** all five steps are done. The [README](README.md) has the findings. This file records the design, what was predicted, and [what changed along the way](#what-changed-along-the-way).

## What gets built

```
┌──────────────┐    TCP    ┌──────────────────────────────┐
│ Load client  │ ────────► │ Server: C++ or Java          │
│ same traffic │           │ read request → store → reply │
│ every time   │ ◄──────── │ limited to 64 MB by Docker   │
└──────┬───────┘           └──────────────▲───────────────┘
       └── a script reads CPU and memory ─┘
```

- **Server:** one thread runs an event loop that handles every connection, so locking plays no part in the comparison. It waits for connections with data, reads them, runs each complete request and sends the replies. C++ uses `epoll` directly, and Java uses an NIO `Selector`, which uses `epoll` on Linux. Neither uses a networking library.
- **Load client:** one C++ program drives both servers. A client with garbage collection pauses of its own would distort the slowest response times.

### Protocol

Plain text over TCP, so it can be tried by hand with `nc`.

| You send | You get back |
|---|---|
| `SET <key> <length>`, then the value on the next line | `OK` |
| `GET <key>` | `VALUE <length>`, then the value on the next line, or `NOT_FOUND` |
| `DEL <key>` | `OK` or `NOT_FOUND` |
| `STATS` | `STATS entries=<n> data_bytes=<n> evictions=<n>` |
| Anything else | `ERROR <reason>` |

Sending the length first lets a value contain anything, including spaces and line breaks. The details:

- Keys are 1 to 250 bytes with no spaces. Values are up to 1 MB and are followed by a line break.
- A client can send many requests without waiting. Replies come back in the same order.
- After most errors the connection carries on. If a mistake in a `SET` or an overlong line hides where the request ends, the server replies and then closes the connection.
- A client that asks for a lot but reads slowly is paused once 256 KB of replies are waiting, so it cannot fill the server's memory or hold up other clients.

### The four stores

Each language gets an ordinary version and a tuned one, because tuned C++ against ordinary Java would not be a fair test.

| | C++ | Java |
|---|---|---|
| **Standard** | `std::unordered_map` plus a linked list | `LinkedHashMap` |
| **Tuned** | One block of memory cut into equal slots, sized at startup to fit a typical entry | The same layout in one large byte array |

All four follow one rule: when the data goes over its budget, remove the least recently used entries until it fits. The budget counts keys plus values, so all four must keep and remove exactly the same entries when given the same requests. The tests check this.

## What gets measured

### Speed

| Metric | How it is measured |
|---|---|
| Most requests per second | The client sends as fast as the server can answer |
| Response time: p50, p90, p99, p99.9, p99.99 and worst | The client sends at a fixed rate and times every reply |
| Response time as load rises | The same test at 25%, 50%, 75% and 90% of the slower server's top speed |
| Time per operation, no network | Direct calls to the store: GET found, GET missing, SET new, SET replace, DEL |
| Lookup time as the store grows | From 1,000 to 1 million entries, without the 64 MB limit. Shows how well each memory layout suits the CPU's caches |
| Startup time | From launch to the first correct reply |
| Warm-up time | Requests per second for each second after launch, until the speed levels off |

### CPU

| Metric | How it is measured |
|---|---|
| CPU time per request | The server's CPU time divided by requests, split into its own code and the operating system |
| Average cores used | CPU time divided by elapsed time. Java can use more than one core even with a one-thread server |
| CPU time by job | CPU time of each thread, grouped into serving requests, garbage collection and compiling code |
| Speed on one core and on two | Shows how much Java's helper threads rely on a spare core |
| System calls per request | Counted with `strace` in a separate run, because it slows the server down |
| Context switches per 1,000 requests | Read from `/proc` |

### Memory

| Metric | How it is measured |
|---|---|
| Entries held in 64 MB | Raise the budget until the server fails, or falls below half the speed it reaches with room to spare |
| Extra bytes per entry | (memory in use − empty server − data) ÷ entries, with Java's heap read straight after a collection |
| Hit rate at 64 MB | The same traffic for every version. Holding more entries means more GETs are found |
| Memory used: empty, steady and peak | Read from `/proc` and from Docker's own count |
| Where the memory goes | Java: heap, class data, compiled code, garbage collector, threads. C++: entries, index, allocator waste |
| Memory allocated per request | Java: garbage collection log. C++: a separate build that counts allocations |
| Growth over time | Memory after long traffic with mixed value sizes. Shows fragmentation |
| Page faults | Read from `/proc` |
| Out-of-memory failures | How often the server is killed or runs out of memory near the limit |

### Garbage collection and compiling (Java only)

C++ has neither, so these explain Java's numbers rather than compare the two.

| Metric | How it is measured |
|---|---|
| Pauses: count, total, p99 and longest | Garbage collection log |
| Share of the run spent paused | Same log |
| Code compiled while running | Methods compiled, and the CPU time that took |

### Size and effort

| Metric | How it is measured |
|---|---|
| Size to ship | The program plus everything it needs to run, and the Docker image |
| Build time | A clean build of each version |
| Lines of code | Each store and server, counted the same way |

### Checks on the results

| Metric | How it is measured |
|---|---|
| Wrong or failed replies | The client checks every reply. The count must be zero |
| Spread between repeats | Lowest and highest of five runs, shown beside each result |

### Not measured

- **Cache misses, instructions per cycle and branch misses:** the cloud machine used to build this hides the CPU's hardware counters, and Docker on a Mac is not expected to show them either. The scripts will record them with `perf` on a Linux machine that exposes them.
- **Power use:** there are no power readings on the cloud machine, and a Mac reports them for the whole computer rather than for one container.
- **Disk:** nothing is saved to disk.

## Test settings

All four versions are tested with values of 16 bytes, 1 KB and 10 KB, and with 16-byte keys. The traffic is 80% GET and 20% SET, with some keys far more popular than others.

| Setting | Base case | Also tested |
|---|---|---|
| Memory limit | 64 MB | 512 MB with the same entries, to see what room to spare changes |
| Server cores | 2 | 1 |
| Connections | 50 | 1 |

One setting changes at a time, rather than testing every combination. Each run is repeated five times in shuffled order, and the middle result is reported.

## Keeping it fair

- Every version gets identical requests in the same order.
- Ordinary C++ is compared with ordinary Java, and tuned with tuned.
- Java gets its best settings: the serial, G1 and Shenandoah collectors, several heap sizes, and compact object headers, with ZGC added at 512 MB. Both the default and the best results are reported.
- Java warms up before timing starts, except in the startup and warm-up tests.
- The server and the client run on separate cores.
- Response time counts from when each request was due to be sent, so a pause cannot hide the requests queued behind it.
- CPU and memory are read from a second container, so measuring does not use up the server's 64 MB.
- Every result records the machine, versions and settings used.

## What to expect

These were written before the 64 MB runs. The [README](README.md#what-i-got-wrong) says how they turned out. The direct benchmark had already changed the picture in two ways:

- For 16-byte values, the ordinary C++ store takes more memory per entry than the ordinary Java one (222 bytes against 138). That leaves out the JVM's own memory, so the first prediction below is now in doubt until the 64 MB runs.
- The tuned stores first used fixed 64-byte slots, which split a 10 KB value into about 170 pieces and made them about three times slower than the ordinary stores. The slot size is now set at startup to fit a typical entry. This suits traffic where most values are a similar size; widely mixed sizes would waste space or split values.

The original predictions:

- C++ holds several times more small entries than ordinary Java. Tuned Java closes part of that gap.
- With 10 KB values the extra bytes per entry stop mattering, but Java's own memory still takes around half of the 64 MB.
- Requests per second come out close, because most of the time goes on the network.
- Java's slowest responses are worse, above all when memory is nearly full.
- Java uses more CPU per request when memory is tight, because it collects garbage more often.

## What changed along the way

- **A third set of Java results:** Java with its own default settings, and Java "set up for 64 MB", which uses a larger heap, compact object headers and only the lighter of its two compilers. The heavier compiler's bursts of memory use got the container killed.
- **Collectors are compared in 512 MB, not 64 MB:** with 800,000 entries, nothing but SETs, and a 300 MB heap. The first versions of this test were too short for some collectors to run at all, so it was made longer.
- **Extra condition:** 16 requests in flight on each connection, for top speed only. It shows the store more clearly, because less of the time goes on the network.
- **Memory allocated per request** comes from a separate run with more requests, so that Java collects often enough to measure it.
- **A fix to the ordinary C++ store:** replacing a value with a smaller one kept the larger buffer, so memory crept up with mixed value sizes. It now gives the memory back. Runs with equal-sized values never took that path.
- **Extra bytes per entry** comes from the direct benchmark, and allocator waste in C++ shows only as growth over time.

## Checked before writing this plan

- Docker enforces the 64 MB limit on the build machine, and CPU, memory, system calls and garbage collection logs can all be read.
- At 64 MB, Java 25 chooses its serial collector and a 32 MB heap by itself. In quick trials, heaps of 40 MB and 48 MB got the container killed with every collector. Shenandoah only ran with a 24 MB heap, and ZGC did not fit even at that size, so ZGC is only used in the 512 MB runs.
- In one rough trial with 100,000 small entries in a 32 MB heap, garbage collection used almost five times as much CPU as the program's own thread. This is why CPU time is split by job.

## Repo layout

```
perf-benchmarks/
└── kv-store/
    ├── PLAN.md
    ├── README.md     how to run it, and the results
    ├── cpp/          both C++ stores and the server
    ├── java/         both Java stores and the server
    ├── load-client/  sends the traffic and times and checks every reply
    ├── tests/        test cases shared by both languages
    ├── scripts/      build, run, read CPU and memory, draw charts
    └── results/      raw numbers, charts and machine details
```

Running it needs only Docker, plus Python for the report. It has only been run on Linux so far, but should work on a Mac too. The numbers will differ from one machine to another, so compare results from the same machine.

## Build order

Each step is pushed to `main` once its tests pass.

1. **Done:** the four stores, checked by one shared set of tests. Run them with `scripts/test.sh`, which needs only Docker
2. **Done:** the direct benchmark, with no network. Run it with `scripts/bench.sh`
3. **Done:** the two TCP servers, checked by one shared set of protocol tests, which `scripts/test.sh` also runs
4. **Done:** the load client, which checks every reply it times, with tests of its own
5. **Done:** the full runs, charts and a README with the results. Run them with `scripts/bench_tcp.sh`, then `python3 scripts/report.py`

## Left out of this round

- Saving to disk, copying data between servers, and more than one server thread
- The Redis protocol and `redis-cli`
- GraalVM native images (Java compiled ahead of time), which would make a good fifth version later
