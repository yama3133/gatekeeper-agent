#!/usr/bin/env bash
# Build a single Lambda zip (both handlers + deps) for python3.13 / arm64.
set -euo pipefail
cd "$(dirname "$0")/.."

rm -rf build dist
mkdir -p build dist

python3 -m pip install --quiet --target build \
  --platform manylinux2014_aarch64 --python-version 3.13 \
  --only-binary=:all: --implementation cp \
  strands-agents markdown

cp src/night_run/handler.py build/night_run.py
cp src/approve/handler.py build/approve.py

(cd build && zip -qr ../dist/gatekeeper.zip . -x '*.pyc' -x '*__pycache__*')
ls -lh dist/gatekeeper.zip
