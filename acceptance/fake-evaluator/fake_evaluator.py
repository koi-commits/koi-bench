#!/usr/bin/env python3
"""Placeholder for the O03 fake evaluator (ADR-002 C). The full implementation (inspect, verify, confirm-findings,
scenario-driven behaviours, call log) is O03 PR2. This file only has to be packaged by scenario-pack and loadable
from suite/fake-evaluator/ inside the scenario world. It is not a trusted judge."""
import sys

if __name__ == "__main__":
    sys.stderr.write("fake_evaluator: placeholder, implemented in O03 PR2\n")
    sys.exit(1)
