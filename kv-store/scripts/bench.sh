#!/bin/sh
# Runs the direct benchmark inside Docker and saves the results in results/.
# Takes about 20 minutes. Add --quick for a short trial, which overwrites the saved results too.
set -eu
cd "$(dirname "$0")/.."
docker build -t kv-store .
mkdir -p results
docker run --rm -v "$PWD/results:/kv-store/results" kv-store python3 scripts/direct_bench.py "$@"
