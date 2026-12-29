# Full-scan benchmark

The benchmark measures the time from starting each CLI to exiting after
repository discovery, Git ignore evaluation, and comparison with an empty
exclusion cache. It does not measure backup speed, live monitoring, NFS
performance, or repeat scans using Blood's persistent index.

## Reproduce

On Apple Silicon, install Xcode, Python 3.9+, Blood 0.0.26 and
[tmignore-rs 0.5.0](https://github.com/IohannRabeson/tmignore-rs/releases/tag/0.5.0).
With `tmignore-rs` and `blood` on `PATH`, run from the project root:

```sh
make build
python3 tools/benchmark.py
```

The [harness](../tools/benchmark.py) downloads the original Swift source
and resolves its dependencies with Xcode. It builds and tests in a temporary
directory, without installing Swift tmignore, using your repositories,
or changing Time Machine exclusions. Setup and compilation are untimed.

## Workload and controls

- **Machine:** Apple M1 Pro, 16 GB RAM, macOS 27.3.1, Xcode 27.3,
  `/usr/bin/git` 2.54.0 (Apple Git-157). All three executables ran natively
  on arm64.
- **Fixture:** 60 independent Git repositories. Each has 20 source files,
  20 ignored `.log` files, and 200 generated files in an ignored `build/`
  tree. Git reports the build tree as one exclusion, giving 21 paths per
  repository. The harness disables system and global Git configuration.
- **Validation:** One untimed detailed scan per tool verifies the exact
  set against the generated paths, normalizing trailing directory slashes.
  Every timed run must also report 1,260 additions.
- **Timing:** Six sequential rounds, one per permutation of the three
  tools, so each runs first, second, and third twice. The harness measures
  elapsed time using Python's monotonic clock around `/usr/bin/time -l`.
  Filesystem caches are warm. Peak RSS is the maximum resident set size
  reported by `time` for each invocation, not a sum across child processes.
- **Configuration:** Rust and Blood use four threads. Rust runs
  `run --dry-run`; Blood runs `run --dry-run --full`. Neither receives
  an existing exclusion list. Rust's legacy import paths point to
  nonexistent files.

### Original Swift tmignore

The harness builds [v1.2.2 at `8f359a4`](https://github.com/samuelmeuli/tmignore/tree/8f359a47e192302c7c02d3a68225cd47c649351a)
in Release mode with a macOS 15 deployment target. The published executable
is Intel-only and the original command has no dry-run flag. In the temporary
source tree, the harness redirects configuration and cache reads and replaces
the calls that apply exclusions and write the cache with a diff count and
optional path output. It retains the original `find` traversal, sequential
Git calls, whitelist matching, and diff calculation. The results compare
the implementations, not the programming languages in isolation.

## Measurements

Wall time in seconds, rounded to three decimals. Medians and speed ratios
use the unrounded values.

| Round | Order | Swift 1.2.2 | Rust 0.5.0 | Blood 0.1.0 |
| ---: | --- | ---: | ---: | ---: |
| 1 | Swift → Rust → Blood | 6.594 | 0.725 | 0.250 |
| 2 | Swift → Blood → Rust | 6.644 | 0.766 | 0.300 |
| 3 | Rust → Swift → Blood | 6.561 | 0.705 | 0.295 |
| 4 | Rust → Blood → Swift | 6.548 | 0.766 | 0.263 |
| 5 | Blood → Swift → Rust | 6.653 | 0.710 | 0.300 |
| 6 | Blood → Rust → Swift | 6.676 | 0.669 | 0.259 |
| **Median** | | **6.619** | **0.718** | **0.279** |
| **Median peak RSS (MiB)** | | **7.02** | **9.73** | **6.12** |
