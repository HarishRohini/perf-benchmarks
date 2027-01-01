#!/bin/sh
# Builds both languages into build/. Needs Linux, a C++20 compiler and Java 25.
# Elsewhere, use scripts/test.sh and scripts/bench.sh, which build inside Docker.
set -eu
cd "$(dirname "$0")/.."
mkdir -p build/java
CXX=${CXX:-c++}
FLAGS="-std=c++20 -Wall -Wextra -Wpedantic"
pids=
compile() {
    "$CXX" $FLAGS "$@" &
    pids="$pids $!"
}
compile -O2 cpp/store_runner.cpp -o build/store_runner
compile -O2 cpp/direct_bench.cpp -o build/direct_bench
compile -O2 cpp/server.cpp -o build/server
compile -O2 cpp/server.cpp cpp/count_allocations.cpp -o build/server_counting
compile -O2 -pthread load-client/load_client.cpp -o build/load_client
# The same programs with memory and undefined-behaviour checks, for the tests only.
CHECKS="-O1 -g -fsanitize=address,undefined -fno-sanitize-recover=all"
compile $CHECKS cpp/store_runner.cpp -o build/store_runner_checked
compile $CHECKS cpp/server.cpp -o build/server_checked
"${JAVA_HOME:+$JAVA_HOME/bin/}javac" --release 25 -Xlint:all -Werror -d build/java java/kv/*.java
for pid in $pids; do wait "$pid"; done
