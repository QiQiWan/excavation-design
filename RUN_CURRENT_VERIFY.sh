#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
scripts/test.sh "${1:-fast}"
