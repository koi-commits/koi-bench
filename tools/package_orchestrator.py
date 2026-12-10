"""Copy the orchestrator entry point to the root of an O08 deliverable."""

import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    destination = parser.parse_args().destination
    source = Path(__file__).resolve().parents[1] / "orchestrator" / "kb.py"
    data = source.read_bytes()
    destination.mkdir(parents=True, exist_ok=True)
    with (destination / "kb.py").open("xb") as output:
        output.write(data)


if __name__ == "__main__":
    main()
