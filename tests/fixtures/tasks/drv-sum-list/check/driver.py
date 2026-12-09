"""Fixture driver: reads /work/cases.json, runs /work/cand/solution.py, prints {"results":[...]}."""
import json, sys
sys.path.insert(0, "/work/cand")
from solution import sum_list
cases = json.load(open("/work/cases.json"))["cases"]
print(json.dumps({"results": [sum_list(c) for c in cases]}))
