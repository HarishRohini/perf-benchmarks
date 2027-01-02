# Key-value store: C++ vs Java in 64 MB

The same small in-memory key-value store (think of a tiny Redis), written in C++20 and Java 25, limited to 64 MB by Docker and given identical traffic over TCP.

**In short:** C++ held more data in every like-for-like test, and has no garbage collection to pause it. But how the store was built mattered as much as the language: Java with a compact design held twice as many small entries as ordinary C++, and answered its slowest requests about as quickly as C++ did.

## Results

Each language has a **standard** store (`std::unordered_map`, `LinkedHashMap`) and a **tuned** one that manages one big block of memory by hand. Java runs twice: with its default settings, and **set up for 64 MB** with a bigger heap, smaller object headers and a lighter compiler.

### Entries held in 64 MB

![Entries held in 64 MB](results/entries.svg)

- **Standard stores:** C++ held 1.6 times as many 16-byte entries as Java by default, and 1.2 times as many as Java set up for 64 MB. With larger values those leads grew to about 2.7 times and 1.7 times.
- **Tuned stores:** C++ held about 3 to 4 times as many as Java by default, and about 1.5 times as many as Java set up for 64 MB.
- **Java's settings matter a lot:** by default it gives its heap only half of the 64 MB. Changing the settings roughly doubled what the tuned store held.

Holding more means finding more. With identical traffic and 16-byte values, the tuned C++ store found 92% of keys, and the tuned Java store 88% when set up for 64 MB and 82% by default.

### Response times

![Response times](results/response-times.svg)

- **Typical requests are a tie,** at about 25 microseconds.
- **Ordinary Java has the worst slow requests:** the slowest 0.1% took 72 ms by default and 6.4 ms when set up for 64 MB, against 0.8 ms in C++. Garbage collection causes this. In this test the default Java store was about 80% full and the C++ one about half full. With 512 MB for both, the gap narrowed to 5.9 ms against 0.6 ms.
- **Tuned Java nearly removes the problem:** it creates no garbage per request, and its slowest 0.1% tied with C++.

### Requests per second

With 50 connections, 16-byte values and one server thread:

| | C++ | Java, default | Java, set up for 64 MB |
|---|---|---|---|
| Standard store | 164,000 | 144,000 | 104,000 |
| Tuned store | 166,000 | 151,000 | 107,000 |

C++ and default Java are too close to call, because most of the time goes on the operating system's network code. The settings that let Java hold more also make it slower: they use only the lighter compiler.

### CPU

![CPU time per request](results/cpu.svg)

The server used about 8 to 10 microseconds of CPU per request in every version, and 6 to 7 of those belonged to the operating system. Looking only at the program's own code, ordinary Java used about twice as much as ordinary C++ (2.7 against 1.4 microseconds).

### Starting up, and size

| | C++ | Java |
|---|---|---|
| Launch to first reply | 3.5 ms | 57 ms |
| Memory with no data | 3.6 MB | 42 MB |
| Smallest Docker image | 0.9 MB | 120 MB |
| Lines of code, standard store | 81 | 62 |
| Lines of code, tuned store | 276 | 298 |

### Which Java collector?

A harder test for garbage collection: 800,000 small entries in the standard store, 512 MB of memory, and 70,000 SETs per second for 50 seconds.

| | Slowest 0.1% | Longest pause | Memory in use | Collections |
|---|---|---|---|---|
| C++ | 0.7 ms | none | 174 MB | none |
| Java, serial | 604 ms | 630 ms | 314 MB | 136 |
| Java, parallel | 45 ms | 58 ms | 320 MB | 9 |
| Java, G1 | 57 ms | 77 ms | 286 MB | 10 |
| Java, Shenandoah | 2.7 ms | 0.2 ms | 370 MB | 3 |
| Java, ZGC | 1.4 ms | 0.2 ms | 354 MB | 16 |

With room to spare, ZGC and Shenandoah bring even ordinary Java close to C++, for about twice the memory. Java picks the serial collector by itself in a 64 MB container, and ZGC did not fit there at all. Shenandoah collected only three times per run, so its figure is the least certain.

Everything else, including system calls, page faults, memory growth and the spread of every result, is in the [full results](results/tcp.md). The [direct benchmark](results/direct.md) times the stores without a network.

## Which would I choose?

- **C++** when memory is the limit, when every slow request matters, or when it has to start instantly.
- **Ordinary Java** when there is memory to spare and an occasional pause of several milliseconds is fine. It is the least code.
- **Tuned Java** when the team already works in Java and needs short pauses. It costs about five times the code of the ordinary store, much like tuned C++ against ordinary C++.

## What I got wrong

The [plan](PLAN.md#what-to-expect) made predictions before anything was measured.

| Prediction | What happened |
|---|---|
| C++ holds several times more small entries than ordinary Java | **Wrong:** 1.2 to 1.6 times |
| With 10 KB values, Java still loses around half the memory | **About right:** C++ held 2.8 times as many by default, and 1.7 times when Java was set up for 64 MB |
| Requests per second come out close | **Right,** against Java's default settings |
| Java's slowest responses are worse | **Right for ordinary Java, wrong for tuned Java** |
| Java uses more CPU per request when memory is tight | **Barely:** the operating system's share hides it |

## How far to trust this

- **The machine is a shared cloud server.** Repeats often differ by a third or more, so treat results whose ranges overlap as ties. Compare versions with each other, not with numbers from another machine.
- **The client and server share one machine,** so a real network would add more delay and narrow the gaps further.
- **The tuned stores were sized for each value size in advance,** which suits this test. Widely mixed sizes would suit them less.
- **One of the timed runs had to be repeated** because Docker killed ordinary Java, on default settings, for using too much memory. It runs close to the 64 MB limit even when it is not full of data.
- **Every reply was checked.** None of the 207 million in the timed speed tests was wrong or missing.

Testing also exposed flaws in my own code. One is worth knowing about: the ordinary C++ store kept a large buffer after its value was replaced by a smaller one, so 60 MB of data grew to 227 MB. With that fixed, it stays at about 86 MB.

## Run it yourself

You need Docker, with at least four CPU cores for the TCP benchmark. It has only been run on Linux so far.

```bash
scripts/test.sh
```

```bash
scripts/bench.sh
```

```bash
scripts/bench_tcp.sh
```

```bash
python3 scripts/report.py
```

These run the tests, time the stores directly (about 20 minutes), run everything over TCP (about 100 minutes), and rebuild the report and charts. The TCP benchmark skips parts that already have results, so to start afresh, delete `results/tcp.json` first. It controls Docker and watches every process on the Docker machine, so read `scripts/bench_tcp.sh` before running it. For a short trial, add `--quick`, which writes to the same results file.

To try a server by hand, see the [protocol](PLAN.md#protocol).
