#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
#
# Rebuild src/web/vendor/vendor.js: three.js (+ OrbitControls) and Preact
# (+ hooks) in one minified ES module, so the studio UI needs no build step
# and the image no Node toolchain. Both are MIT; their licence texts go in
# src/web/vendor/THIRD_PARTY_LICENSES.txt, which ships next to the bundle.
# Templates use src/web/html.js (ours), not a third-party template tag.
# Run on a dev machine with Node; commit the result. Bump versions here,
# deliberately.
set -euo pipefail
THREE=0.187.0 PREACT=11.3.0 ESBUILD=0.25.12
here=$(cd "$(dirname "$0")/.." && pwd)
out="$here/src/web/vendor"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
npm init -y >/dev/null
npm install --silent --no-audit --no-fund "three@$THREE" "preact@$PREACT" "esbuild@$ESBUILD"
cat > entry.js <<'JS'
export * as THREE from "three";
export { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
export { h, render, Fragment } from "preact";
export { useState, useEffect, useRef, useMemo, useCallback } from "preact/hooks";
JS
banner="/* partsmith studio vendor bundle, built by scripts/vendor-web.sh. three@$THREE: Copyright three.js authors. preact@$PREACT: Copyright Jason Miller. Both MIT; full texts in THIRD_PARTY_LICENSES.txt. SPDX-License-Identifier: MIT */"
npx esbuild entry.js --bundle --format=esm --minify --legal-comments=eof \
  --banner:js="$banner" --outfile="$out/vendor.js"
{
  echo "Third-party code in vendor.js (scripts/vendor-web.sh)."
  for pkg in "three@$THREE" "preact@$PREACT"; do
    echo
    echo "==== $pkg (MIT) ===="
    echo
    cat "node_modules/${pkg%@*}/LICENSE"
  done
} > "$out/THIRD_PARTY_LICENSES.txt"
