# Results over TCP, in 64 MB

Made by `scripts/report.py` from [`tcp.json`](tcp.json), which holds every number. The [README](../README.md) explains what they mean.

Measured on 2027-01-02: Intel(R) Xeon(R) Processor @ 2.30GHz, 4 cores, Linux 6.18.44-fc-v5796, Docker 29.10.2, Java 25.0.5.1, GCC 15.2.0. The server has two cores and the load client the other two. 5 repeats in shuffled order.

Where a cell shows a range, it is the median, then the lowest and highest repeat. This is a shared cloud machine, so treat results whose ranges overlap as ties.

## Entries held in 64 MB

The most entries each version kept while answering at no less than half its normal speed.

| Version | 16 bytes | 1 KB | 10 KB |
|---|---|---|---|
| C++ standard | 301,568 | 52,743 | 5,842 |
| Java standard | 192,448 | 19,778 | 2,095 |
| Java standard, set up for 64 MB | 242,484 | 30,790 | 3,515 |
| C++ tuned | 952,320 | 59,580 | 5,941 |
| Java tuned | 305,536 | 19,289 | 1,476 |
| Java tuned, set up for 64 MB | 619,008 | 39,069 | 3,842 |

![Entries held](entries.svg)

What happened just above the limit, and the Java settings that held the most:

| Version | Value size | Just above the limit | Java settings |
|---|---|---|---|
| C++ standard | 16 bytes | killed by Docker for using too much memory | - |
| C++ standard | 1 KB | killed by Docker for using too much memory | - |
| C++ standard | 10 KB | killed by Docker for using too much memory | - |
| Java standard | 16 bytes | less than half speed | Java's own choice |
| Java standard | 1 KB | less than half speed | Java's own choice |
| Java standard | 10 KB | less than half speed | Java's own choice |
| Java standard, set up for 64 MB | 16 bytes | killed by Docker for using too much memory | `-XX:+UseSerialGC -XX:+UseCompactObjectHeaders -XX:TieredStopAtLevel=1 -Xmx44m -Xmn6m` |
| Java standard, set up for 64 MB | 1 KB | less than half speed | `-XX:+UseSerialGC -XX:+UseCompactObjectHeaders -XX:TieredStopAtLevel=1 -Xmx44m -Xmn6m` |
| Java standard, set up for 64 MB | 10 KB | less than half speed | `-XX:+UseSerialGC -XX:+UseCompactObjectHeaders -XX:TieredStopAtLevel=1 -Xmx44m -Xmn6m` |
| C++ tuned | 16 bytes | killed by Docker for using too much memory | - |
| C++ tuned | 1 KB | killed by Docker for using too much memory | - |
| C++ tuned | 10 KB | killed by Docker for using too much memory | - |
| Java tuned | 16 bytes | Java ran out of heap | Java's own choice |
| Java tuned | 1 KB | Java ran out of heap | Java's own choice |
| Java tuned | 10 KB | killed by Docker for using too much memory | Java's own choice |
| Java tuned, set up for 64 MB | 16 bytes | Java ran out of heap | `-XX:+UseSerialGC -XX:+UseCompactObjectHeaders -XX:TieredStopAtLevel=1 -Xmx44m -Xmn2m` |
| Java tuned, set up for 64 MB | 1 KB | Java ran out of heap | `-XX:+UseSerialGC -XX:+UseCompactObjectHeaders -XX:TieredStopAtLevel=1 -Xmx44m -Xmn2m` |
| Java tuned, set up for 64 MB | 10 KB | Java ran out of heap | `-XX:+UseSerialGC -XX:+UseCompactObjectHeaders -XX:TieredStopAtLevel=1 -Xmx44m -Xmn2m` |

### Hit rate

Identical traffic over more keys than any version can hold. Each version is filled to 95% of its limit, and a key that is not found is then stored.

| Version | 16 bytes | 1 KB | 10 KB |
|---|---|---|---|
| C++ standard | 81.6% | 89.5% | 88.7% |
| Java standard | 77.6% | 78.2% | 74.6% |
| Java standard, set up for 64 MB | 79.6% | 83.3% | 81.6% |
| C++ tuned | 91.9% | 91.0% | 89.0% |
| Java tuned | 81.7% | 78.0% | 69.9% |
| Java tuned, set up for 64 MB | 88.0% | 86.0% | 82.9% |

## Speed

Every version holds the same number of entries here: 153,958 entries of 16 bytes, 15,431 entries of 1 KB, 1,180 entries of 10 KB.

### Most requests per second

| Version | 16 bytes | 1 KB | 10 KB |
|---|---|---|---|
| C++ standard | 164,326 (149,100 to 182,800) | 179,320 (104,861 to 189,101) | 134,189 (88,556 to 136,535) |
| Java standard | 144,319 (87,655 to 158,039) | 139,340 (122,128 to 150,155) | 92,330 (83,840 to 101,499) |
| Java standard, set up for 64 MB | 104,359 (101,274 to 130,096) | 98,994 (80,492 to 120,414) | 74,457 (72,248 to 78,792) |
| C++ tuned | 165,822 (120,855 to 194,396) | 186,986 (173,667 to 210,458) | 119,106 (98,772 to 139,752) |
| Java tuned | 151,467 (146,904 to 172,451) | 151,354 (128,182 to 164,950) | 92,849 (82,857 to 121,184) |
| Java tuned, set up for 64 MB | 106,893 (85,042 to 135,681) | 118,735 (66,817 to 143,074) | 89,382 (68,991 to 110,837) |

### Response times

In microseconds, at a fixed rate that is the same for every version: half the top speed of the slowest one.

**16 bytes, 43,724 requests per second**

| Version | p50 | p90 | p99 | p99.9 | p99.99 | max |
|---|---|---|---|---|---|---|
| C++ standard | 25.1 (21.8 to 26.4) | 35.8 (28.9 to 38.9) | 77.8 (62.5 to 154) | 778 (360 to 2,064) | 1,819 (999 to 2,785) | 2,108 (1,262 to 2,968) |
| Java standard | 24.3 (21.0 to 26.4) | 45.1 (28.9 to 54.3) | 56,099 (50,332 to 75,498) | 72,352 (64,487 to 104,858) | 75,009 (67,109 to 106,955) | 75,009 (67,246 to 107,006) |
| Java standard, set up for 64 MB | 23.8 (23.0 to 27.1) | 31.7 (30.0 to 41.5) | 166 (79.9 to 1,655) | 6,422 (6,095 to 16,384) | 7,537 (7,143 to 18,874) | 7,733 (7,407 to 19,056) |
| C++ tuned | 24.3 (21.8 to 26.6) | 33.3 (28.2 to 39.4) | 64.5 (62.5 to 223) | 541 (213 to 1,393) | 975 (778 to 2,326) | 1,151 (1,033 to 2,595) |
| Java tuned | 22.8 (22.5 to 25.1) | 32.0 (28.7 to 41.5) | 71.7 (56.8 to 311) | 344 (213 to 1,376) | 934 (795 to 2,589) | 1,228 (972 to 3,269) |
| Java tuned, set up for 64 MB | 25.6 (24.1 to 26.9) | 35.8 (32.8 to 41.0) | 114 (69.6 to 590) | 1,376 (406 to 2,851) | 2,294 (967 to 5,440) | 2,701 (1,167 to 5,799) |

**1 KB, 56,298 requests per second**

| Version | p50 | p90 | p99 | p99.9 | p99.99 | max |
|---|---|---|---|---|---|---|
| C++ standard | 22.8 (21.5 to 24.1) | 33.3 (28.9 to 35.3) | 72.7 (68.6 to 270) | 844 (215 to 2,720) | 1,704 (1,008 to 4,096) | 2,482 (1,254 to 4,370) |
| Java standard | 23.8 (20.5 to 25.3) | 46.1 (30.0 to 73.7) | 12,845 (7,471 to 17,039) | 17,564 (13,894 to 29,360) | 19,136 (16,777 to 31,715) | 19,274 (16,883 to 31,715) |
| Java standard, set up for 64 MB | 23.8 (22.5 to 26.6) | 42.0 (29.4 to 52.2) | 2,130 (1,671 to 3,801) | 18,088 (3,670 to 22,282) | 20,447 (5,112 to 24,599) | 20,667 (5,290 to 24,599) |
| C++ tuned | 22.0 (21.2 to 24.8) | 32.0 (30.7 to 48.6) | 71.7 (62.5 to 549) | 364 (213 to 1,671) | 1,081 (623 to 2,720) | 1,305 (1,150 to 3,093) |
| Java tuned | 23.0 (21.5 to 28.4) | 31.2 (27.6 to 49.2) | 69.6 (59.4 to 192) | 1,130 (426 to 2,392) | 2,687 (1,245 to 3,113) | 3,112 (1,530 to 3,692) |
| Java tuned, set up for 64 MB | 23.3 (21.2 to 24.8) | 34.3 (27.6 to 94.2) | 95.2 (78.8 to 11,141) | 1,425 (532 to 17,302) | 3,670 (1,049 to 17,783) | 3,872 (1,230 to 17,783) |

**10 KB, 42,015 requests per second**

| Version | p50 | p90 | p99 | p99.9 | p99.99 | max |
|---|---|---|---|---|---|---|
| C++ standard | 26.6 (25.1 to 27.9) | 42.0 (31.2 to 45.6) | 103 (61.4 to 197) | 1,130 (172 to 1,884) | 1,917 (549 to 3,113) | 2,179 (759 to 3,519) |
| Java standard | 25.9 (25.9 to 30.2) | 49.2 (46.1 to 65.5) | 5,046 (4,981 to 5,767) | 7,274 (6,685 to 8,913) | 7,995 (7,537 to 11,272) | 8,141 (7,652 to 11,512) |
| Java standard, set up for 64 MB | 29.4 (27.1 to 30.2) | 63.0 (46.6 to 262) | 3,244 (2,785 to 5,112) | 7,995 (6,947 to 9,699) | 8,782 (8,061 to 10,617) | 8,782 (8,216 to 10,744) |
| C++ tuned | 25.9 (24.8 to 34.3) | 36.4 (33.3 to 48.1) | 77.8 (64.5 to 95.2) | 655 (256 to 852) | 1,556 (999 to 3,080) | 2,238 (1,233 to 3,315) |
| Java tuned | 28.9 (23.3 to 30.2) | 41.0 (28.9 to 44.0) | 108 (65.0 to 124) | 1,311 (811 to 6,619) | 2,458 (1,950 to 8,258) | 2,576 (2,062 to 8,428) |
| Java tuned, set up for 64 MB | 28.7 (25.9 to 30.7) | 43.5 (38.4 to 54.8) | 385 (94.2 to 3,015) | 2,163 (430 to 10,092) | 2,884 (991 to 12,452) | 3,170 (1,217 to 13,145) |

![Response times](response-times.svg)

### As load rises

p99.9 in microseconds, 16-byte values.

| Version | 21,862/s | 43,724/s | 65,585/s | 78,702/s |
|---|---|---|---|---|
| C++ standard | 295 (137 to 483) | 778 (360 to 2,064) | 803 (336 to 1,344) | 737 (262 to 1,933) |
| Java standard | 76,546 (39,322 to 100,663) | 72,352 (64,487 to 104,858) | 93,323 (76,546 to 110,100) | 96,469 (71,303 to 118,489) |
| Java standard, set up for 64 MB | 5,374 (3,047 to 6,422) | 6,422 (6,095 to 16,384) | 72,352 (7,340 to 98,566) | 7,274 (6,750 to 116,392) |
| C++ tuned | 1,245 (101 to 3,637) | 541 (213 to 1,393) | 1,065 (205 to 1,409) | 471 (215 to 1,245) |
| Java tuned | 672 (324 to 2,196) | 344 (213 to 1,376) | 582 (377 to 8,651) | 1,262 (385 to 9,306) |
| Java tuned, set up for 64 MB | 492 (180 to 1,262) | 1,376 (406 to 2,851) | 2,196 (475 to 3,572) | 1,327 (512 to 7,602) |

### Changing one thing at a time

16-byte values. Most requests per second:

| Version | Base case | 512 MB instead of 64 | 1 core instead of 2 | 1 connection instead of 50 | 16 requests in flight per connection |
|---|---|---|---|---|---|
| C++ standard | 164,326 (149,100 to 182,800) | 157,712 (127,409 to 218,277) | 161,437 (143,094 to 167,508) | 26,106 (25,055 to 29,922) | 814,121 (646,983 to 1,039,989) |
| Java standard | 144,319 (87,655 to 158,039) | 148,281 (128,784 to 166,362) | 153,708 (108,361 to 169,075) | 26,891 (24,584 to 28,313) | 641,549 (545,928 to 893,885) |
| Java standard, set up for 64 MB | 104,359 (101,274 to 130,096) | 123,918 (100,550 to 133,832) | 127,276 (116,748 to 132,338) | 23,596 (22,666 to 27,356) | 642,650 (560,246 to 656,550) |
| C++ tuned | 165,822 (120,855 to 194,396) | 173,523 (153,996 to 199,838) | 190,737 (132,021 to 195,435) | 29,099 (27,336 to 29,668) | 1,485,374 (1,344,564 to 1,916,758) |
| Java tuned | 151,467 (146,904 to 172,451) | 177,359 (157,419 to 191,172) | 173,152 (148,714 to 188,749) | 26,601 (25,004 to 29,226) | 1,297,464 (991,190 to 1,544,221) |
| Java tuned, set up for 64 MB | 106,893 (85,042 to 135,681) | 122,390 (100,338 to 153,848) | 127,565 (99,253 to 135,209) | 24,208 (22,954 to 28,175) | 872,861 (735,134 to 1,114,972) |

p99.9 in microseconds, at half the slowest version's top speed in that column:

| Version | Base case, 43,724/s | 512 MB instead of 64, 55,420/s | 1 core instead of 2, 67,286/s | 1 connection instead of 50, 12,734/s |
|---|---|---|---|---|
| C++ standard | 778 (360 to 2,064) | 647 (168 to 975) | 1,278 (344 to 3,047) | 918 (250 to 5,308) |
| Java standard | 72,352 (64,487 to 104,858) | 5,898 (5,243 to 6,357) | 93,323 (81,789 to 99,615) | 688 (143 to 5,112) |
| Java standard, set up for 64 MB | 6,422 (6,095 to 16,384) | 8,258 (6,488 to 8,782) | 7,864 (7,471 to 8,323) | 5,308 (274 to 7,733) |
| C++ tuned | 541 (213 to 1,393) | 2,294 (154 to 2,621) | 541 (492 to 2,261) | 287 (209 to 1,180) |
| Java tuned | 344 (213 to 1,376) | 1,884 (377 to 2,818) | 1,130 (975 to 3,342) | 746 (254 to 2,081) |
| Java tuned, set up for 64 MB | 1,376 (406 to 2,851) | 1,245 (352 to 1,638) | 762 (549 to 1,524) | 1,229 (158 to 38,273) |

### Startup and warm-up

Milliseconds from launch to the first correct reply, outside Docker:

| C++ standard | Java standard | C++ tuned | Java tuned |
|---|---|---|---|
| 3.47 (3.04 to 4.35) | 56.9 (51.7 to 63.3) | 3.40 (2.93 to 3.91) | 60.5 (51.4 to 72.9) |

![Warm-up](warm-up.svg)

## CPU

At the fixed rates above, in 64 MB. CPU time per request, in microseconds:

| Version | 16 bytes | 1 KB | 10 KB |
|---|---|---|---|
| C++ standard | 8.75 (7.60 to 9.21) | 7.19 (6.84 to 8.26) | 10.1 (9.04 to 11.4) |
| Java standard | 9.03 (7.89 to 9.55) | 8.75 (6.97 to 9.06) | 11.3 (10.9 to 13.2) |
| Java standard, set up for 64 MB | 9.61 (9.09 to 11.3) | 9.59 (8.35 to 11.0) | 12.8 (12.3 to 13.7) |
| C++ tuned | 7.78 (7.09 to 8.75) | 7.42 (6.39 to 7.90) | 9.40 (9.16 to 13.3) |
| Java tuned | 8.12 (7.72 to 8.75) | 7.99 (7.55 to 9.90) | 12.0 (9.28 to 12.8) |
| Java tuned, set up for 64 MB | 9.89 (8.98 to 11.2) | 9.19 (7.95 to 9.95) | 11.7 (10.7 to 13.4) |

With 16-byte values, by who used it. The program's own share and the operating system's share add up to about the total, and so do the four jobs. Each cell is its own middle result, so the sums are not exact:

| Version | Own code | Operating system | Serving requests | Collecting garbage | Compiling | Other threads | Cores used | Context switches per 1,000 requests |
|---|---|---|---|---|---|---|---|---|
| C++ standard | 1.37 | 7.32 | 8.81 | 0.00 | 0.00 | 0.00 | 0.38 | 775 |
| Java standard | 2.74 | 6.46 | 8.00 | 0.86 | 0.00 | 0.00 | 0.39 | 752 |
| Java standard, set up for 64 MB | 3.32 | 6.29 | 9.49 | 0.11 | 0.00 | 0.00 | 0.42 | 615 |
| C++ tuned | 0.91 | 6.86 | 7.78 | 0.00 | 0.00 | 0.00 | 0.34 | 735 |
| Java tuned | 1.66 | 6.69 | 8.06 | 0.00 | 0.00 | 0.00 | 0.35 | 840 |
| Java tuned, set up for 64 MB | 3.32 | 6.80 | 9.83 | 0.00 | 0.00 | 0.00 | 0.43 | 566 |

![CPU by job](cpu.svg)

System calls per request, counted in a separate run with 512 MB:

| Version | Total | The most used |
|---|---|---|
| C++ standard | 2.03 | `recvfrom` 1.00, `sendto` 1.00, `epoll_wait` 0.02 |
| C++ tuned | 2.03 | `recvfrom` 1.00, `sendto` 1.00, `epoll_wait` 0.02 |
| Java standard | 2.08 | `write` 1.00, `read` 1.00, `futex` 0.02 |
| Java tuned | 2.07 | `read` 1.00, `write` 1.00, `epoll_wait` 0.02 |

## Memory

In MB. Idle is a server with no entries. The others are at the fixed rates above. Java's figures can pass 64 MB because they include program files that the system shares and does not charge to the container. Docker's count is what the limit applies to.

| Version | Idle | 16 bytes: in use | 1 KB: in use | 10 KB: in use | 16 bytes: peak | 16 bytes: Docker's peak count |
|---|---|---|---|---|---|---|
| C++ standard | 3.6 | 36.0 | 21.9 | 15.7 | 36.0 | 33.3 |
| Java standard | 42.1 | 79.5 | 81.0 | 81.7 | 82.1 | 58.7 |
| Java standard, set up for 64 MB | 40.8 | 77.8 | 82.9 | 83.7 | 77.8 | 56.7 |
| C++ tuned | 3.7 | 14.0 | 19.8 | 15.4 | 14.0 | 11.4 |
| Java tuned | 42.1 | 65.0 | 71.0 | 70.5 | 65.3 | 42.2 |
| Java tuned, set up for 64 MB | 40.7 | 55.3 | 60.1 | 60.1 | 55.3 | 34.2 |

Where Java's memory goes with 153,958 small entries, in MB, by its own accounting. Java may hold less in memory than it has set aside:

| Version | Java Heap | Class | Metaspace | Code | GC | Compiler | Thread | Symbol | Everything else | Methods compiled |
|---|---|---|---|---|---|---|---|---|---|---|
| Java standard | 32.0 | 0.3 | 0.9 | 7.7 | 0.1 | 0.9 | 0.9 | 1.1 | 14.1 | 586 |
| Java tuned | 18.2 | 0.3 | 0.9 | 8.0 | 0.1 | 0.2 | 0.9 | 1.1 | 14.7 | 728 |
| Java standard, set up for 64 MB | 42.9 | 0.3 | 0.6 | 2.7 | 0.2 | 0.1 | 0.8 | 1.1 | 15.1 | 322 |
| Java tuned, set up for 64 MB | 18.2 | 0.3 | 0.7 | 2.7 | 0.1 | 0.1 | 0.8 | 1.1 | 14.9 | 332 |

Bytes allocated per request, 16-byte values:

| Version | Bytes |
|---|---|
| C++ standard | 5.44 |
| C++ tuned | 1.74 |
| Java standard | 57.4 |
| Java tuned | 0.00 |
| Java standard, set up for 64 MB | 62.4 |
| Java tuned, set up for 64 MB | 0.00 |

Memory over time while values of 16 bytes to 4 KB replace each other, in MB, with 512 MB allowed and 60 MB of data:

| Version | At the start | Halfway | At the end | Requests |
|---|---|---|---|---|
| C++ standard | 83.1 | 85.4 | 85.6 | 20,395,787 |
| C++ tuned | 79.0 | 79.0 | 79.2 | 24,370,429 |
| Java standard | 270.9 | 349.7 | 349.7 | 22,597,395 |
| Java tuned | 149.9 | 169.8 | 188.5 | 20,543,222 |

Page faults that had to read from disk, per run, 16-byte values:

| Version | Page faults |
|---|---|
| C++ standard | 0 (0 to 0) |
| Java standard | 0 (0 to 0) |
| Java standard, set up for 64 MB | 0 (0 to 0) |
| C++ tuned | 0 (0 to 0) |
| Java tuned | 0 (0 to 0) |
| Java tuned, set up for 64 MB | 0 (0 to 0) |

## Java's pauses

In 64 MB at full speed, for each run of 3 seconds. Times in milliseconds:

| Version | Value size | Pauses | Total | p99 | Longest | Share of time paused |
|---|---|---|---|---|---|---|
| Java standard | 16 bytes | 4.00 | 249 | 87.2 | 87.2 | 8.3% |
| Java standard | 1 KB | 13.0 | 186 | 24.1 | 24.1 | 6.2% |
| Java standard | 10 KB | 67.0 | 216 | 7.42 | 7.42 | 7.2% |
| Java standard, set up for 64 MB | 16 bytes | 4.00 | 37.6 | 9.16 | 9.16 | 1.2% |
| Java standard, set up for 64 MB | 1 KB | 15.0 | 76.4 | 20.0 | 20.0 | 2.5% |
| Java standard, set up for 64 MB | 10 KB | 94.0 | 144 | 8.21 | 8.21 | 4.8% |
| Java tuned | 16 bytes | 1.00 | 1.74 | 1.74 | 1.74 | 0.1% |
| Java tuned | 1 KB | 1.00 | 1.43 | 1.43 | 1.43 | 0.0% |
| Java tuned | 10 KB | 1.00 | 1.22 | 1.22 | 1.22 | 0.0% |
| Java tuned, set up for 64 MB | 16 bytes | 1.00 | 1.17 | 1.17 | 1.17 | 0.0% |
| Java tuned, set up for 64 MB | 1 KB | 1.00 | 0.99 | 0.99 | 0.99 | 0.0% |
| Java tuned, set up for 64 MB | 10 KB | 2.00 | 1.97 | 1.27 | 1.27 | 0.1% |

### Which collector?

A bigger test for Java's garbage collectors: 800,000 small entries in the standard store, with 512 MB and a 300 MB heap, at 70,000 SETs per second for 50 seconds. Response times in microseconds:

| Setup | p50 | p99 | p99.9 | Worst | CPU per request | Memory in use, MB | Collections | Longest pause, ms |
|---|---|---|---|---|---|---|---|---|
| C++ standard | 21.8 (21.8 to 22.5) | 120 (79.9 to 135) | 680 (647 to 2,589) | 7,074 (3,174 to 10,570) | 7.41 | 173.8 | - | - |
| Java, serial | 21.8 (21.5 to 22.8) | 301,990 (262,144 to 348,127) | 603,980 (578,814 to 637,534) | 630,531 (612,494 to 659,444) | 7.91 | 314.0 | 136 | 630 |
| Java, parallel | 21.2 (20.2 to 21.5) | 8,913 (8,389 to 9,699) | 44,564 (42,467 to 46,137) | 57,782 (56,274 to 64,831) | 7.45 | 320.2 | 9 | 57.5 |
| Java, G1 | 20.7 (20.5 to 25.3) | 11,010 (8,192 to 23,331) | 57,147 (54,526 to 57,147) | 80,296 (71,982 to 82,994) | 7.67 | 286.1 | 10 | 77.4 |
| Java, Shenandoah | 21.5 (21.2 to 22.0) | 139 (77.8 to 201) | 2,687 (688 to 4,981) | 7,746 (6,191 to 12,670) | 8.49 | 370.1 | 3 | 0.22 |
| Java, ZGC | 21.5 (20.5 to 22.8) | 125 (68.6 to 148) | 1,425 (909 to 2,425) | 5,327 (4,189 to 15,307) | 8.64 | 353.9 | 16 | 0.16 |

## Size and effort

|  | C++ | Java |
|---|---|---|
| Smallest image that runs the server | 0.9 MB | 119.8 MB |
| Time to compile the server | 1.5 s | 0.8 s |
| Lines of code: standard store | 81 | 62 |
| Lines of code: tuned store | 276 | 298 |
| Lines of code: protocol | 104 | 131 |
| Lines of code: server | 189 | 155 |

## Checks

The load client checked every reply in these tables. Wrong or missing replies: 0 of 206,730,342.

Servers that died during a timed run, which was then repeated: 

- speed, 1 connection, 16 bytes, Java standard