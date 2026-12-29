"""Compare proposed exclusion sets without applying any backup changes."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time


HOME = Path.home()
STATE = HOME / "Library/Caches/tmignore-blood-shadow"
LOG = STATE / "runs.jsonl"
CONFIG = HOME / ".config/tmignore-rs/config.json"
LIVE = HOME / "Library/Caches/tmignore-rs/cache.db"
BLOOD = Path(__file__).resolve().parents[1] / "tmignore-blood"
RUST = shutil.which("tmignore-rs") or "/opt/homebrew/bin/tmignore-rs"


def rust_paths(stdout):
    # Rust's --details is line-oriented. Reject ambiguous output instead of
    # silently counting truncated paths as mismatches.
    lines = stdout.split("\n")
    summary = re.compile(r"Added (\d+) paths? to the backup exclusion list")
    expected = None
    paths = set()
    for line in lines:
        match = summary.fullmatch(line)
        if match:
            expected = int(match[1])
        elif line == "No changes to the backup exclusion list":
            expected = 0
        elif line.startswith("+ /"):
            paths.add(line[2:])
        elif expected is not None and line:
            raise ValueError("ambiguous Rust --details output")
    if expected != len(paths):
        raise ValueError(f"Rust reported {expected} additions, parsed {len(paths)}")
    return paths


def run(cmd, name, record, tmp):
    start = time.monotonic()
    result = subprocess.run(cmd, cwd=tmp, capture_output=True, timeout=360)
    record[name + "_seconds"] = round(time.monotonic() - start, 3)
    if result.returncode:
        raise RuntimeError(f"{name} exit {result.returncode}: {result.stderr[-500:].decode(errors='replace')}")
    return result.stdout.decode(), result.stderr.decode(errors="replace")


def blood(config, cache, name, record, tmp):
    cmd = [BLOOD, "--config", config, "--cache", cache, "run",
           "--dry-run", "-0", "--update-index"]
    if name == "full":
        cmd.append("--full")
    out, err = run(cmd, name, record, tmp)
    record[name + "_mode"] = err.split("\n", 1)[0]
    record[name + "_warnings"] = err.count("Skipping ")
    index = json.loads(Path(f"{cache}.index").read_text())
    record[name + "_skipped"] = int(re.search(r"^Skipped: (\d+)$", err, re.M)[1])
    if out and not out.endswith("\0"):
        raise ValueError(f"incomplete {name} snapshot")
    paths = set(out.split("\0")) - {""}
    record[name + "_uncached"] = len(paths - set(index["paths"]))
    return paths


def compare(record, tmp):
    config = tmp / "config.json"
    config.write_bytes(CONFIG.read_bytes())
    # All three runs start with empty ownership caches. Only the discovery
    # index survives across samples. Never pass the live DB to a CLI.
    inc = blood(config, STATE / "incremental.json", "incremental", record, tmp)
    cmd = [RUST, "--config", config, "--cache", tmp / "rust.db",
           "--legacy-config", tmp / "absent.cfg", "--legacy-cache", tmp / "absent.db",
           "run", "--dry-run", "--details"]
    out, err = run(cmd, "rust", record, tmp)
    rust = rust_paths(out if "backup exclusion list" in out else err)
    record["rust_warnings"] = (out + err).count("Failed to find ignored file")
    full = blood(config, tmp / "full.json", "full", record, tmp)
    record.update(rust=len(rust), full=len(full), incremental=len(inc))
    diffs = {"rust_only": rust - full, "full_only": full - rust,
             "incremental_missing": full - inc, "incremental_extra": inc - full}
    record.update({k: len(v) for k, v in diffs.items()})
    if any(diffs.values()):
        file = STATE / f"diff-{time.time_ns()}.json"
        file.write_text(json.dumps({k: sorted(v) for k, v in diffs.items()}, indent=2))
        record["diff"] = file.name
    # The daemon's actual state is a separate observation: it can lag Git.
    try:
        with closing(sqlite3.connect(LIVE.as_uri() + "?mode=ro", uri=True)) as db:
            live = {os.fsdecode(row[0]) for row in db.execute("SELECT DISTINCT path FROM paths")}
        record.update(live=len(live), live_missing=len(rust - live), live_extra=len(live - rust))
    except sqlite3.Error as error:
        record["live_error"] = str(error)
    record["status"] = "match" if inc == rust == full else "difference"


def sample():
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record = {"utc": datetime.now(timezone.utc).isoformat(), "status": "error"}
        try:
            with tempfile.TemporaryDirectory(dir=STATE) as tmp:
                compare(record, Path(tmp))
        except Exception as error:
            record["error"] = str(error)
        with LOG.open("a") as log:
            log.write(json.dumps(record) + "\n")
        print(json.dumps(record, indent=2))
        return int(record["status"] == "error")


def summary():
    rows = [json.loads(line) for line in LOG.read_text().splitlines()] if LOG.exists() else []
    print(f"{len(rows)} samples:", dict(Counter(row["status"] for row in rows)))
    for row in rows:
        print(row["utc"], row["status"], row.get("incremental_mode", ""),
              row.get("diff", row.get("error", "")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", action="store_true")
    if parser.parse_args().summary:
        summary()
    else:
        raise SystemExit(sample())
