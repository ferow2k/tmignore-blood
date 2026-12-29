"""CLI tests. Opt in to real Time Machine changes on disposable files."""
from contextlib import closing
import json
import os
import shutil
import sqlite3
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

BIN = Path(__file__).resolve().parents[1] / "tmignore-blood"
live = unittest.skipUnless(
    os.environ.get("TMIGNORE_LIVE_TESTS") == "1",
    "run make test-live when Time Machine is idle",
)


class CliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo with spaces"
        self.cache = self.base / "cache.json"
        self.config = self.base / "config.json"
        self.cmd = [BIN, "--cache", self.cache, "--config", self.config]
        subprocess.run(["/usr/bin/git", "init", "-q", self.root], check=True)
        self.rules = self.root / ".gitignore"
        self.rules.write_text("build/\n*.log\n")
        self.build = self.root / "build"
        self.build.mkdir()
        (self.build / "artifact").write_bytes(b"abc")
        self.log = self.root / "a\nb.log"
        self.log.write_text("data")
        (self.root / "link.log").symlink_to(self.rules)
        self.configure([])

    def configure(self, whitelist):
        self.config.write_text(json.dumps(dict(
            search_directories=[str(self.root)], ignored_directories=[],
            whitelist_patterns=whitelist, threads=2, debounce_duration="100ms")))

    def cli(self, *args):
        return subprocess.check_output([*self.cmd, *args], text=True)

    def test_dry(self):
        self.assertIn("+2 -0", self.cli("run", "--dry-run"))
        self.assertFalse(self.cache.exists())
        self.assertFalse(Path(f"{self.cache}.index").exists())
        snapshot = self.cli("run", "--dry-run", "-0")
        self.assertCountEqual(snapshot.split("\0"), [str(self.log), str(self.build), ""])
        self.assertIn("Rules: excluded", self.cli("check", self.build / "artifact"))
        self.configure(["*.log"])
        self.assertIn("+1 -0", self.cli("run", "--dry-run"))

    def test_replay_discovery(self):
        # Watch a directory containing repositories, not the repo itself.
        search = self.base / "src"
        search.mkdir()
        config = json.loads(self.config.read_text())
        config["search_directories"] = [str(search)]
        self.config.write_text(json.dumps(config))
        index = Path(f"{self.cache}.index")

        def compare():
            args = ["run", "--dry-run", "--details"]
            actual = self.cli(*args, "--update-index")
            full = self.cli(*args, "--full")
            def additions(text):
                return sorted(s for s in text.splitlines() if s.startswith("+ "))
            self.assertEqual(additions(actual), additions(full))
            self.assertFalse(self.cache.exists())
            return actual

        self.assertIn("Scan: full", compare())
        # FSEvents can deliver the search directory's creation after the
        # first cursor. Consume that batch before testing the idle case.
        warm = compare()
        self.assertIn("Scan: incremental", warm)
        if "0 roots" not in warm:
            warm = compare()
        self.assertIn("Scan: incremental (0 roots)", warm)
        repo = search / "project"
        subprocess.run(["git", "init", "-q", repo], check=True)
        rules = repo / ".gitignore"
        rules.write_text("*.log\n")
        log = repo / "new.log"
        log.touch()
        self.assertIn(str(log), compare())
        log.unlink()
        self.assertNotIn(str(log), compare())
        log.touch()
        rules.write_text("*.txt\n")
        self.assertNotIn(str(log), compare())
        rules.write_text("*.log\n")
        moved = search / "renamed"
        repo.rename(moved)
        self.assertIn(str(moved / "new.log"), compare())
        shutil.rmtree(moved)
        self.assertIn("+0 -0", compare())
        config["whitelist_patterns"] = ["*.log"]
        self.config.write_text(json.dumps(config))
        self.assertIn("Scan: full", compare())
        index.write_text("invalid")
        self.assertIn("Scan: full", compare())
        data = json.loads(index.read_text())
        data["cursor"] = 0
        index.write_text(json.dumps(data))
        self.assertIn("Scan: full", compare())

    def test_import(self):
        db = self.base / "old.db"
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("CREATE TABLE paths(path BLOB, repository BLOB)")
            con.execute("INSERT INTO paths VALUES (?,NULL)", (bytes(self.log),))
            con.execute("INSERT INTO paths VALUES (?,NULL)", (str(self.build),))
        self.cli("import", db, "--dry-run")
        self.assertFalse(self.cache.exists())
        self.cli("import", db)
        self.assertEqual(self.cli("list", "-0"), f"{self.log}\0{self.build}\0")
        self.assertIn("Time Machine: included", self.cli("check", self.log))
        self.assertIn("+0 -0", self.cli("run", "--dry-run"))
        self.assertIn("+2 -0", self.cli("run", "--dry-run", "--verify"))

    def test_parallel_walk(self):
        # More siblings than one batch, duplicate roots, and a repo that
        # must be pruned before descending into the generated directory.
        children = [self.root / str(i) for i in range(145)]
        for child in children:
            child.mkdir()
        for repo in [*children[::16], self.build / "generated"]:
            subprocess.run(["git", "init", "-q", repo], check=True)
            (repo / ".gitignore").write_text("*.tmp\n")
            (repo / "ignored.tmp").touch()
        (self.root / "back").symlink_to(self.root)
        expected = {str(self.root), *(str(p) for p in children[::16])}
        config = json.loads(self.config.read_text())
        config["search_directories"] += [str(children[0]), str(self.root)]
        for width in [1, 4]:
            config["threads"] = width
            self.config.write_text(json.dumps(config))
            result = self.cli("run", "--dry-run", "--details")
            repos = [s[5:] for s in result.splitlines() if s.startswith("repo ")]
            self.assertCountEqual(repos, expected)
            self.assertIn("+12 -0", result)
            self.assertIn("+12 -0", self.cli("run", "--dry-run"))

    @live
    def test_external_exclusion(self):
        self.cli("run")
        other = [BIN, "--config", self.config, "--cache", self.base / "other.json"]
        subprocess.check_output([*other, "run"])
        self.assertEqual(subprocess.check_output([*other, "list"]), b"")
        subprocess.check_output([*other, "reset"])
        self.assertIn("Time Machine: excluded", self.cli("check", self.build))
        self.cli("reset")

    @live
    def test_broken_worktree_preserves_cache(self):
        self.cli("run")
        (self.root / ".git").rename(self.root / "saved")
        (self.root / ".git").write_text("gitdir: missing\n")
        result = subprocess.run([*self.cmd, "run"], capture_output=True, text=True, check=True)
        self.assertIn("Skipping", result.stderr)
        self.assertEqual(self.cli("list", "-0"), f"{self.log}\0{self.build}\0")
        self.cli("reset")

    @live
    def test_round_trip(self):
        self.assertIn("+2 -0", self.cli("run"))
        self.assertEqual(self.cli("list", "-0"), f"{self.log}\0{self.build}\0")
        self.assertEqual(self.cli("stats", "size"), "7\n")
        self.assertNotEqual(self.cli("stats", "last-update"), "never\n")
        self.assertIn("Time Machine: excluded", self.cli("check", self.build))
        modified = self.cache.stat().st_mtime_ns
        self.assertIn("+0 -0", self.cli("run"))
        self.assertEqual(self.cache.stat().st_mtime_ns, modified)
        self.configure(["*.log"])
        self.assertIn("+0 -1", self.cli("run"))
        self.assertIn("Time Machine: included", self.cli("check", self.log))
        self.assertIn("+0 -1", self.cli("reset", "--dry-run"))
        self.assertIn("+0 -1", self.cli("reset"))
        self.assertIn("Time Machine: included", self.cli("check", self.build))
        self.assertEqual(self.cli("list"), "")

    def test_nested_and_tracked(self):
        nested = self.root / "nested"
        subprocess.run(["git", "init", "-q", nested], check=True)
        (nested / ".gitignore").write_text("*.tmp\n")
        (nested / "excluded.tmp").touch()
        subprocess.run(["git", "-C", self.root, "add", "-f", self.log], check=True)
        result = self.cli("run", "--dry-run", "--details")
        self.assertIn("+2 -0", result)
        self.assertIn("excluded.tmp", result)
        self.assertNotIn(str(self.log), result)

    def test_check_skips_unrelated_repos(self):
        unrelated = self.root / "broken"
        unrelated.mkdir()
        (unrelated / ".git").write_text("gitdir: missing\n")
        nested = self.root / "nested"
        subprocess.run(["git", "init", "-q", nested], check=True)
        (nested / ".gitignore").write_text("*.tmp\n")
        ignored = nested / "test.tmp"
        ignored.touch()
        r = subprocess.run([*self.cmd, "check", ignored, self.build / "artifact", self.rules],
                           text=True, capture_output=True, check=True)
        self.assertNotIn("broken", r.stderr)
        self.assertIn(f"excluded by '{ignored}'", r.stdout)
        self.assertIn(f"excluded by '{self.build}'", r.stdout)
        self.assertIn(f"{self.rules}\n  Rules: included", r.stdout)

    @live
    def test_monitor(self):
        proc = subprocess.Popen([*self.cmd, "monitor"])
        try:
            def wait_for(count):
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and proc.poll() is None:
                    if self.cache.exists() and len(json.loads(self.cache.read_text())["paths"]) == count:
                        return
                    time.sleep(.1)
                self.fail(f"monitor did not reach {count} paths")
            wait_for(2)
            (self.root / "new.log").touch()
            wait_for(3)
            self.configure(["*.log"])
            wait_for(1)
        finally:
            proc.terminate()
            proc.wait()
        self.cli("reset")


if __name__ == "__main__":
    unittest.main()
