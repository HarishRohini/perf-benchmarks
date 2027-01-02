# perf-benchmarks

The same program written in more than one language, then measured.

| Project | What it compares | Result in one line |
|---|---|---|
| [Key-value store](kv-store/README.md) | C++20 and Java 25, each limited to 64 MB of memory | C++ held 1.2 to 4 times as much data; a careful design matched it on slow requests in Java |
