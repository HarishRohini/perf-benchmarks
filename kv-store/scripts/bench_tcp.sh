#!/bin/sh
# Runs the TCP benchmark under Docker and saves the results in results/. Takes over an hour.
# Arguments go to scripts/tcp_bench.py. For a short trial: scripts/bench_tcp.sh --quick
#
# The benchmark's container is given control of Docker, so that it can start the servers, and can see
# every process on the Docker machine, so that it can read their CPU and memory use.
set -eu
cd "$(dirname "$0")/.."
docker build -t kv-store .
size_of() {
    docker build -q --target "$1" -t "kv-store-$1" . >/dev/null
    id=$(docker create "kv-store-$1")
    docker export "$id" | wc -c | tr -d ' '
    docker rm "$id" >/dev/null
}
cpp=$(size_of ship-cpp)
java=$(size_of ship-java)
mkdir -p results
docker run --rm --pid=host --network=host --cap-add=SYS_PTRACE --security-opt seccomp=unconfined \
    -e SHIP_CPP_BYTES="$cpp" -e SHIP_JAVA_BYTES="$java" \
    -v /var/run/docker.sock:/var/run/docker.sock -v "$PWD/results:/kv-store/results" \
    kv-store python3 scripts/tcp_bench.py "$@"
