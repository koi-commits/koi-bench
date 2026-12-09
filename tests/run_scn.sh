#!/bin/bash
# usage: run_scn.sh <orch_dir> [bug]  -> prints judge verdict
set -e
W=$(mktemp -d); cp -r "$1" "$W/orch"; mkdir -p "$W/suite" "$W/files"; cp -r ../acceptance/fake-supervisor ../acceptance/fake-evaluator "$W/suite/"
cp scenario.json "$W/scenario.json"; python3 -c 'import json,sys;sc=json.load(open("scenario.json"));[open(sys.argv[1]+"/files/"+k,"w").write(json.dumps(v)) for k,v in sc["files"].items()]' "$W"
echo '{}' > "$W/fake_script.json"; echo '{}' > "$W/fake_eval_script.json"
[ -n "${2:-}" ] && echo "$2" > "$W/orch/bug.txt"
python3 ../g0/lib/kb_scenario_exec.py "$W" > "$W/exec.jsonl"
if [ -d "$W/root" ]; then tar -C "$W/root" -cf "$W/root.tar" .; RT=(--root-tar "$W/root.tar"); else RT=(); fi
KB_ALLOW_ROOT_FOR_TESTS=1 python3 ../g0/lib/kb_evaltool.py scenario-judge --scenario scenario.json --exec "$W/exec.jsonl" "${RT[@]}"
rm -rf "$W"
