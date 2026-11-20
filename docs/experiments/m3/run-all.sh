#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/../../.."
for cell in b0:1 b1:1 b1:2 b0:2 b0:3 b1:3; do
    "scripts/m2/start-${cell%:*}.sh" .venv/bin/python -m docs.experiments.m3.run "${cell#*:}" "${1:?supply a fresh output root}"
done
