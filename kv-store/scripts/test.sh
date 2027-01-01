#!/bin/sh
# Builds and tests everything inside Docker, so nothing else needs installing.
# Any arguments are passed to "docker build".
set -eu
cd "$(dirname "$0")/.."
docker build "$@" -t kv-store .
docker run --rm kv-store
