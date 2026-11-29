#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-fast}"
export PITGUARD_NUMERIC_THREADS="${PITGUARD_NUMERIC_THREADS:-1}"
export OPENBLAS_NUM_THREADS="$PITGUARD_NUMERIC_THREADS"
export OMP_NUM_THREADS="$PITGUARD_NUMERIC_THREADS"
export MKL_NUM_THREADS="$PITGUARD_NUMERIC_THREADS"
export NUMEXPR_NUM_THREADS="$PITGUARD_NUMERIC_THREADS"
export VECLIB_MAXIMUM_THREADS="$PITGUARD_NUMERIC_THREADS"

cd "$ROOT_DIR"
python3 scripts/verify_current_version_contract.py
python3 -m compileall -q services/api/app

mapfile -t TEST_FILES < <(find verification/tests -maxdepth 1 -type f -name "test_*.py" | sort)
if [[ ${#TEST_FILES[@]} -eq 0 ]]; then
  echo "[PitGuard] No tests found under verification/tests." >&2
  exit 2
fi

if [[ "$MODE" == "fast" ]]; then
  PYTHONPATH="$ROOT_DIR/services/api" python3 -m pytest -q verification/tests
elif [[ "$MODE" == "full-isolated" ]]; then
  for test_file in "${TEST_FILES[@]}"; do
    printf "\n==> %s\n" "$test_file"
    PYTHONPATH="$ROOT_DIR/services/api" python3 -m pytest -q "$test_file" --maxfail=1
  done
else
  echo "Usage: $0 [fast|full-isolated]" >&2
  exit 2
fi
