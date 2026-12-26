#!/usr/bin/env bash
# Runs the assembled kit against a throwaway gateway. Quick settings and a build machine: the numbers mean nothing.
# usage: smoke.sh KIT_DIR
set -euo pipefail
spike=$(cd "$(dirname "$0")/.." && pwd); kit=$1
dir=$(mktemp -d /tmp/kit.XXXX)
"$spike/dev/gateway.sh" "$dir" 17680 > "$dir.log" 2>&1 &
gateway=$!
trap 'kill $gateway; cat "$dir.log"' EXIT
for _ in $(seq 60); do [ -s "$dir/state/access-token" ] && curl -s -o /dev/null http://127.0.0.1:17680/ && break; sleep 0.5; done
wrap=(); [ "$(uname)" = Linux ] && wrap=(xvfb-run -a -s "-screen 0 1400x1000x24")
{ echo http://127.0.0.1:17680; cat "$dir/state/access-token"; } | KIT_QUICK=1 KIT_DEBUG=1 ${wrap[@]+"${wrap[@]}"} "$kit/kit"
if grep -qF "$(cat "$dir/state/access-token")" "$kit/results.json" || grep -q '127.0.0.1' "$kit/results.json"; then echo "results leak the gateway"; exit 1; fi
python3 - "$kit/results.json" <<'PY'
import json, sys
candidates = json.load(open(sys.argv[1]))['candidates']
missing = {'dashboard-chromium', 'tauri-webgl', 'tauri-dom', 'native', 'electron-webgl'} - set(candidates)
bad = [f'{c}.{k}: {v["error"]}' for c, steps in candidates.items() for k, v in steps.items() if isinstance(v, dict) and 'error' in v]
bad += [f'{c}: {s["error"]}' for c, s in candidates.items() if 'error' in s]
print('\n'.join(['missing: ' + ', '.join(missing)] * bool(missing) + bad) or 'every step reported')
sys.exit(bool(missing or bad))
PY
rm "$kit/results.json"
