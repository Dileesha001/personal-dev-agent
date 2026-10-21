"""Explicit worker smoke test; offline chat never enables this implicitly."""
import argparse
from dataclasses import asdict
import json

from .docker import DockerWorker, WorkerError


def main():
    parser = argparse.ArgumentParser(description="Run a fixed local isolated-worker demo")
    parser.add_argument("--image", required=True, help="Reviewed local immutable sha256 image ID")
    args = parser.parse_args()
    try:
        result = DockerWorker(args.image).run({"main.py": "import os\nprint('isolated worker uid=' + str(os.getuid()))\n"})
    except WorkerError as error:
        parser.exit(1, f"Worker error: {error}\n")
    print(json.dumps(asdict(result)))
    if result.status != "completed":
        parser.exit(1)


if __name__ == "__main__":
    main()
