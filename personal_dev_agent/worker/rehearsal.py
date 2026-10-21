"""Local slug-fix rehearsal; creates no remote fixture, branch or PR."""
import argparse
import json
from pathlib import Path
import tempfile

from personal_dev_agent.config import Settings
from .docker import DockerWorker, WorkerLimits, WorkerError
from .development import DevelopmentService, FileEdit, content_digest, _git


SLUG = 'def make_slug(text: str) -> str:\n    return text.lower().replace(" ", "-")\n'
FIXED = 'def make_slug(text: str) -> str:\n    return "-".join(text.lower().split())\n'
BASE_TEST = '''import unittest
from slug import make_slug

class SlugTests(unittest.TestCase):
    def test_simple_words(self):
        self.assertEqual(make_slug("Hello World"), "hello-world")
'''
REGRESSION_TEST = BASE_TEST + '''
class WhitespaceTests(unittest.TestCase):
    def test_behavior_table(self):
        for value, expected in [("Hello World", "hello-world"), ("  Hello   World  ", "hello-world"),
                                ("Hello\\tWorld\\nAgain", "hello-world-again"), (" \\t\\n ", ""),
                                ("", ""), ("Version 2!", "version-2!")]:
            with self.subTest(value=value):
                self.assertEqual(make_slug(value), expected)
'''


def rehearse(image_id):
    with tempfile.TemporaryDirectory(prefix="pda-slug-fixture-") as temporary:
        root = Path(temporary).resolve()
        hooks = root / "empty-hooks"
        hooks.mkdir()
        _git(root, hooks, "init")
        (root / "tests").mkdir()
        for name, text in {"slug.py": SLUG, "tests/test_slug.py": BASE_TEST}.items():
            (root / name).write_text(text, encoding="utf-8", newline="")
        _git(root, hooks, "add", "slug.py", "tests/test_slug.py")
        _git(root, hooks, "commit", "-m", "Local deterministic fixture")
        base = _git(root, hooks, "rev-parse", "HEAD").decode().strip()
        settings = Settings(workspace=root, repositories=frozenset({"local/slug-fixture"}))
        worker = DockerWorker(image_id, limits=WorkerLimits(timeout_seconds=15))
        return DevelopmentService(settings, worker).run(repository="local/slug-fixture", base_sha=base,
            read_paths=("slug.py", "tests/test_slug.py"), write_paths=frozenset({"slug.py", "tests/test_slug.py"}),
            regression_edits=(FileEdit("tests/test_slug.py", content_digest(BASE_TEST), REGRESSION_TEST),),
            edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),))


def main():
    parser = argparse.ArgumentParser(description="Run the local three-phase slug-fix rehearsal")
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    try:
        result = rehearse(args.image).report
    except WorkerError as error:
        parser.exit(1, f"Worker error: {error}\n")
    print(json.dumps(result, indent=2))
    if result["status"] != "completed":
        parser.exit(1)


if __name__ == "__main__":
    main()
