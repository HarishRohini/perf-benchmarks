#!/bin/sh
# Builds both languages into build/. Needs a C++20 compiler and Java 25.
set -eu
cd "$(dirname "$0")/.."
mkdir -p build/java
CXX=${CXX:-c++}
"$CXX" -std=c++20 -O2 -Wall -Wextra -Wpedantic cpp/store_runner.cpp -o build/store_runner &
pid1=$!
# The same program with memory and undefined-behaviour checks, for the tests only.
"$CXX" -std=c++20 -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=all \
    cpp/store_runner.cpp -o build/store_runner_checked &
pid2=$!
"$CXX" -std=c++20 -O2 -Wall -Wextra -Wpedantic cpp/direct_bench.cpp -o build/direct_bench &
pid3=$!
"${JAVA_HOME:+$JAVA_HOME/bin/}javac" --release 25 -Xlint:all -Werror -d build/java java/kv/*.java
wait $pid1
wait $pid2
wait $pid3
