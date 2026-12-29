"""Compare full scans on a disposable local fixture. No Time Machine writes."""
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
SWIFT_REV = "8f359a47e192302c7c02d3a68225cd47c649351a"  # v1.2.2
NAMES = ("Swift", "Rust", "Blood")


def build_swift(tmp):
    """Build the original scanner with isolated paths and a dry-run endpoint."""
    source = tmp / "swift"
    subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", "v1.2.2",
                    "https://github.com/samuelmeuli/tmignore.git", source], check=True)
    revision = subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True)
    if revision.strip() != SWIFT_REV:
        raise RuntimeError("unexpected tmignore revision")
    swift = source / "tmignore"
    config = swift / "Config.swift"
    cache = swift / "Cache.swift"
    main = swift / "main.swift"
    config.write_text(config.read_text().replace(
        'NSString(string: "~/.config/tmignore/config.json").expandingTildeInPath',
        'ProcessInfo.processInfo.environment["BENCH_CONFIG"]!'))
    text = cache.read_text()
    start = text.index("FileManager.default.urls(")
    end = text.index("private lazy var cacheFilePath")
    cache.write_text(text[:start] + 'ProcessInfo.processInfo.environment["BENCH_CACHE"]!\n\t' + text[end:])
    text = main.read_text()
    start = text.index("// Add/remove backup exclusions")
    end = text.index('logger.info("Finished update")')
    text = text[:start] + '''print("diff: +\\(exclusionsToAdd.count) -\\(exclusionsToRemove.count)")
        if ProcessInfo.processInfo.environment["BENCH_DETAILS"] != nil {
            for path in exclusionsToAdd { print("+ " + path) }
        }
        ''' + text[end:]
    main.write_text(text)
    if 'environment["BENCH_CONFIG"]' not in config.read_text() or "TimeMachine." in text[:text.index("class ListCommand")]:
        raise RuntimeError("unexpected Swift source layout")
    build = tmp / "build"
    subprocess.run(["xcodebuild", "-quiet", "-project", source / "tmignore.xcodeproj",
                    "-scheme", "tmignore", "-configuration", "Release",
                    "-derivedDataPath", build, "-destination", "platform=macOS,arch=arm64",
                    "MACOSX_DEPLOYMENT_TARGET=15.0", "CODE_SIGNING_ALLOWED=NO",
                    "build"], check=True)
    return build / "Build/Products/Release/tmignore"


def fixture(root, env):
    expected = set()
    for i in range(60):
        repo = root / f"project {i:02d}"
        subprocess.run(["/usr/bin/git", "init", "-q", repo], check=True, env=env)
        (repo / ".gitignore").write_text("build/\n*.log\n")
        expected.add(repo / "build")
        for j in range(20):
            src = repo / "src" / str(j)
            src.mkdir(parents=True)
            (src / "code.txt").touch()
            log = src / "output.log"
            log.touch()
            expected.add(log)
            artifacts = repo / "build" / str(j)
            artifacts.mkdir(parents=True)
            for k in range(10):
                (artifacts / str(k)).touch()
    return expected


def measure(cmd, env, expected, details=False):
    start = time.monotonic()
    p = subprocess.run(["/usr/bin/time", "-l", *cmd], env=env, text=True,
                       capture_output=True, check=True, timeout=180)
    seconds = time.monotonic() - start
    output = p.stdout + "\n" + p.stderr
    count = re.search(r"(?:diff: \+|Dry run: \+|Added )(\d+)", output)
    if not count or int(count[1]) != len(expected):
        raise RuntimeError(f"unexpected exclusion count from {cmd[0]}: {output[-1500:]}")
    if details:
        paths = {Path(line[2:]) for line in output.splitlines() if line.startswith("+ /")}
        if paths != expected:
            raise RuntimeError(f"{cmd[0]}: {len(expected ^ paths)} mismatching paths")
    rss = int(re.search(r"(\d+)\s+maximum resident set size", output)[1])
    return seconds, rss / 1048576


def benchmark(tmp):
    blood = ROOT / "tmignore-blood"
    rust = shutil.which("tmignore-rs")
    if not rust or not blood.exists():
        raise SystemExit("Install tmignore-rs and run make build first.")
    for binary in (rust, blood):
        subprocess.run([binary, "--version"], check=True)
    swift = build_swift(tmp)
    root = tmp / "projects"
    config = tmp / "config.json"
    config.write_text(json.dumps(dict(search_directories=[str(root)], ignored_directories=[],
                                      whitelist_patterns=[], threads=4, debounce_duration="2s")))
    original = tmp / "original.json"
    original.write_text(json.dumps(dict(searchPaths=[str(root)], ignoredPaths=[], whitelist=[])))
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(BENCH_CONFIG=str(original), BENCH_CACHE=str(tmp / "empty"),
               GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
               XDG_CONFIG_HOME=str(tmp / "xdg"), LC_ALL="C")
    expected = fixture(root, env)
    commands = {
        "Swift": [swift, "run"],
        "Rust": [rust, "--config", config, "--cache", tmp / "rust.db",
                 "--legacy-config", tmp / "unused.cfg", "--legacy-cache", tmp / "unused.db",
                 "run", "--dry-run"],
        "Blood": [blood, "--config", config, "--cache", tmp / "blood.json",
                  "run", "--dry-run", "--full"],
    }
    for name, cmd in commands.items():
        measure(cmd + ([] if name == "Swift" else ["--details"]),
                dict(env, BENCH_DETAILS="1"), expected, details=True)
        print(name, "verified", len(expected), "paths", flush=True)
    results = {name: [] for name in NAMES}
    for order in itertools.permutations(NAMES):
        for name in order:
            results[name].append(measure(commands[name], env, expected))
    for name, samples in results.items():
        times, memory = zip(*samples)
        print(name, "seconds, MiB:", samples)
        print(name, "medians:", statistics.median(times), statistics.median(memory))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        benchmark(Path(directory).resolve())
