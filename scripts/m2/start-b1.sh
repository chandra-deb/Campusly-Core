#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/../.."
exec .venv/bin/python -m scripts.m2.lab b1 "$@"
