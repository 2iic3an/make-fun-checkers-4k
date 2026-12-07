#!/bin/bash
# run one practice trial (trial $1) and score it
T=${1:-0}
KIT=~/make-fun/kit-min
STATE=~/make-fun/checkers-4k/state-trial$T
rm -rf "$STATE"; mkdir -p "$STATE" "$KIT/env-trial"
cp "$KIT/env/gauntlet.json" "$KIT/env-trial/gauntlet.json" 2>/dev/null
if [ "$T" != "0" ]; then cp "$KIT/env/gauntlet-$T.json" "$KIT/env-trial/gauntlet.json"; fi
export MAKEFUN_ENV_DATA_DIR="$KIT/env-trial" MAKEFUN_STATE_DIR="$STATE" MAKEFUN_ENV_PORT=8091
node "$KIT/server.mjs" > "$STATE/server.log" 2>&1 &
SRV=$!
sleep 2
export no_proxy=127.0.0.1,localhost; export MAKEFUN_ENV_URL=http://127.0.0.1:8091
/usr/bin/time -p python3 main.py > "$STATE/engine.log" 2> "$STATE/engine.err"
kill $SRV 2>/dev/null
export MAKEFUN_OUTPUT_DIR="$STATE/export" MAKEFUN_REFERENCE_DIR="$KIT/ref" MAKEFUN_SCORES_DIR="$STATE/scores"
node "$KIT/score.mjs"
cat "$STATE/scores/scores.json" 2>/dev/null
