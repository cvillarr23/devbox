#!/usr/bin/env bash
# Runs the assembled kit against a throwaway gateway. Quick settings and a build machine: the numbers mean nothing.
# usage: smoke.sh KIT_DIR
set -euo pipefail
spike=$(cd "$(dirname "$0")/.." && pwd); kit=$1
dir=$(mktemp -d /tmp/kit.XXXX)
"$spike/dev/gateway.sh" "$dir" 17680 > "$dir.log" 2>&1 &
gateway=$!
# On a Mac, records where each Zellij process is, since a frozen one can only be explained while it is still running.
stacks() {
  [ "$(uname)" = Darwin ] || return 0
  mkdir -p stacks; ps -axo pid,ppid,stat,etime,command | grep '[z]ellij' > stacks/processes.txt || return 0
  for pid in $(awk '{print $1}' stacks/processes.txt); do sample "$pid" 2 -file "stacks/$pid.txt" > /dev/null 2>&1 & samples+=($!); done
  wait "${samples[@]}" || true
}
samples=()
finish() { status=$?; [ $status = 0 ] || stacks; kill $gateway; tail -40 "$dir.log"; exit $status; }
trap finish EXIT
for _ in $(seq 60); do [ -s "$dir/state/access-token" ] && curl -s -o /dev/null http://127.0.0.1:17680/ && break; sleep 0.5; done
wrap=()
if [ "$(uname)" = Linux ]; then
  wrap=(xvfb-run -a -s "-screen 0 1400x1000x24")
  # A build machine has no graphics card, so Chromium must be told to draw WebGL in software.
  export KIT_HOST_ARGS="--enable-unsafe-swiftshader --use-gl=angle --use-angle=swiftshader"
fi
${wrap[@]+"${wrap[@]}"} python3 "$spike/kit/hand.py" "$kit" http://127.0.0.1:17680 "$dir/state/access-token"
rm "$kit/results.json"
# Electron makes the output it shares non-blocking, which breaks whoever writes to it next, hence the cat.
{ echo http://127.0.0.1:17680; cat "$dir/state/access-token"; } | KIT_QUICK=1 KIT_DEBUG=1 ${wrap[@]+"${wrap[@]}"} "$kit/kit" 2>&1 | cat
if grep -qF "$(cat "$dir/state/access-token")" "$kit/results.json" || grep -q '127.0.0.1' "$kit/results.json"; then echo "results leak the gateway"; exit 1; fi
python3 - "$kit/results.json" <<'PY'
import json, sys
results = json.load(open(sys.argv[1]))
candidates = results['candidates']
missing = {'dashboard-chromium', 'tauri-webgl', 'tauri-dom', 'native', 'electron-webgl'} - set(candidates)
bad = [f'{c}.{k}: {v["error"]}' for c, steps in candidates.items() for k, v in steps.items() if isinstance(v, dict) and 'error' in v]
bad += [f'{c}: {s["error"]}' for part in ('candidates', 'background') for c, s in results[part].items() if 'error' in s]
bad += [f'background {c}: {s}' for c, s in results['background'].items() if not s.get('load_with_background')]
bad += ['sessions left behind'] * bool(results['sessions_left_behind'])
missing |= {'background'} if len(results['background']) != 2 else set()
print('keychain:', json.dumps(results.get('update'), indent=1))
print('\n'.join(['missing: ' + ', '.join(missing)] * bool(missing) + bad) or 'every step reported')
sys.exit(bool(missing or bad))
PY
rm "$kit/results.json"
