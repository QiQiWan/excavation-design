#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
printf '%s\n' '[PitGuard] V3.88.0 verification filename is retained as a compatibility alias.'
exec ./RUN_CURRENT_VERIFY.sh "${1:-fast}"
