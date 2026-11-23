#!/bin/sh
# Build the VideoToolbox super-resolution probe/upscaler (no network, no installs).
set -eu
cd "$(dirname "$0")"
mkdir -p build
nice -n 10 xcrun swiftc -O -swift-version 6 -target arm64-apple-macos26.0 \
  -framework VideoToolbox -framework CoreVideo -framework CoreMedia -framework ImageIO \
  -o build/vtsr main.swift
echo "built $(pwd)/build/vtsr"
