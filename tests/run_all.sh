#!/bin/bash
# Offline regression suite for koi-bench rc5. Run from the bundle root: bash tests/run_all.sh
# Linux only (CI is authoritative); Windows-native Python is not supported.
set -u
cd "$(dirname "$0")"
export KB_ALLOW_ROOT_FOR_TESTS=1
rc=0
for t in test_evaltool.py test_probe_eval.py test_relay_logic.py test_tool_evidence.py test_o01_manifest.py test_o02_state.py test_o04_cas.py test_o05_recover.py test_benchmark_contract.py test_o03_infra.py test_o03_fakes.py test_o07_scenarios.py test_i01_gates.py test_s06_fix.py; do
  python3 "$t" > /tmp/kb-$t.log 2>&1 && { echo "PASS $t ($(grep -c '^PASS' /tmp/kb-$t.log) checks)"; grep '^SUMMARY' /tmp/kb-$t.log || true; } || { echo "FAIL $t"; cat /tmp/kb-$t.log; rc=1; }
done
check() { out=$(./run_scn.sh "$1" ${2:-}); echo "$out" | grep -q "\"verdict\": \"$3\"" && echo "PASS scenario $1 ${2:-} -> $3" || { echo "FAIL scenario $1 ${2:-}: $out"; rc=1; }; }
check toy "" pass; check ../acceptance/null-stub "" fail; check toy dup_promo fail; check toy no_cas fail
for bug in bad_vhash bad_eval zero_checks partial_checks; do
  out=$(./run_scn.sh toy $bug); echo "$out" | grep -q '"verdict": "fail"' && echo "$out" | grep -q 'O3 ' && echo "PASS scenario toy $bug -> fail (O3)" || { echo "FAIL scenario toy $bug: $out"; rc=1; }
done
bash -n ../g0/kb-provision.sh && echo "PASS bash -n kb-provision.sh" || rc=1
for f in ../g0/kb-supervisor ../g0/kb-relay ../g0/kb-probe ../g0/lib/*.py; do python3 -m py_compile "$f" || rc=1; done && echo "PASS py_compile"
for f in ../acceptance/fake-evaluator/fake_evaluator.py ../acceptance/fake-supervisor/fake_supervisor.py ../acceptance/null-stub/kb.py; do
  python3 -c "import ast,sys; ast.parse(open(sys.argv[1],'rb').read())" "$f" && echo "PASS parse $(basename "$f")" || rc=1
done
exit $rc
