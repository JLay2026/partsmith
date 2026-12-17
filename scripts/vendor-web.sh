#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
#
# Rebuild src/web/vendor/vendor.js: three.js (+ OrbitControls), Preact
# (+ hooks) and htm in one minified ES module, so the studio UI needs no
# build step and the image no Node toolchain. Run on a dev machine with
# Node; commit the result. Bump versions here, deliberately.
set -euo pipefail
THREE=0.187.0 PREACT=11.3.0 HTM=3.1.1 ESBUILD=0.25.12
here=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
npm init -y >/dev/null
npm install --silent --no-audit --no-fund "three@$THREE" "preact@$PREACT" "htm@$HTM" "esbuild@$ESBUILD"
cat > entry.js <<'JS'
export * as THREE from "three";
export { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
export { h, render, Fragment } from "preact";
export { useState, useEffect, useRef, useMemo, useCallback } from "preact/hooks";
import htm from "htm";
import { h } from "preact";
export const html = htm.bind(h);
JS
banner="/* partsmith studio vendor bundle: three@$THREE (MIT, three.js authors), preact@$PREACT (MIT, Jason Miller), htm@$HTM (Apache-2.0, Google). Built by scripts/vendor-web.sh. */"
npx esbuild entry.js --bundle --format=esm --minify --legal-comments=none \
  --banner:js="$banner" --outfile="$here/src/web/vendor/vendor.js"
