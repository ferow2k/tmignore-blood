# Contributing

Use the Blood version in the [build instructions](README.md#build-and-try).
The macOS workflow pins the matching compiler archive and SHA-256 checksum.
Python 3 is needed for the CLI tests and comparison tool only.

## Source layout

The files under `src/` share the `tmignore_blood` namespace. `package.blood`
defines the entry point and native linkage.

| Area | Files |
| --- | --- |
| Argument parsing, command dispatch, configuration | `cli.blood`, `main.blood`, `config.blood` |
| Repository traversal, Git rules, path boundaries | `scan.blood`, `git.blood`, `paths.blood` |
| One-shot discovery, mount handling, live events | `index.blood`, `mounts.blood`, `monitor.blood` |
| Ownership records, exclusion changes, inspection | `cache.blood`, `time_machine.blood`, `status.blood` |
| macOS bindings and implementation | `macos.blood`, `native/macos.c` |

Keep the discovery index separate from the ownership cache. Discovery
can be rebuilt from Git, but the cache tells `reset` which exclusions
belong to this tool. A skipped subtree must not cause its previously
managed paths to be removed.

## Checks

```sh
make check       # blood check + blood lint
make test        # checks, release build, Blood tests, read-only CLI tests
make test-live   # same, plus real exclusion changes on disposable files
```

`make test-live` requires an idle Time Machine. The CLI suite in
`tests/test_cli.py` creates temporary Git repositories, configuration,
and caches. CI runs `make test` on macOS. To use a toolchain outside
`PATH`, pass `BLOOD=/path/to/blood` to `make`.

## Performance

See [the benchmark guide](docs/benchmarks.md) to compare full scans with
the original Swift tmignore and tmignore-rs on generated repositories.

## Publishing a release

Set the same version in `package.blood`, `src/cli.blood` (help), and
`src/main.blood` (`--version`). After merging to `main`, tag the tested
commit and push just that tag, for example:

```sh
git tag -a v0.1.0 -m "tmignore-blood 0.1.0"
git push origin v0.1.0
```

CI runs `make test`, checks the `vMAJOR.MINOR.PATCH` tag against the
manifest and executable, and publishes the tested macOS arm64 archive and
`SHA256SUMS.txt` to GitHub Releases. Only the publishing job has write
access. For a local packaging check, run `make build` followed by
`bash tools/package-release.sh v0.1.0` and inspect `dist/`.

If a tag run fails before publishing because the macOS runner is unavailable,
retry from `main` on the alternate runner with
`gh workflow run ci.yml --ref main -f tag=v0.1.0 -f runner=macos-26`. The workflow checks out
and tests the existing tag. It does not replace an existing release.

## Compare with tmignore-rs

With `tmignore-rs` installed and configured:

```sh
make build
python3 tools/shadow.py
python3 tools/shadow.py --summary
```

Each sample runs three dry scans with the Rust configuration: Blood with
its persistent discovery index, Rust with an empty temporary cache, and
a forced full Blood scan. The first indexed sample is a cold scan. The
script compares actual paths, including network paths, and separately
reads the running Rust service's cache to measure drift. It never passes
that cache to either scanner.

Results live in `~/Library/Caches/tmignore-blood-shadow/`. The scans run
sequentially, so files changing during a sample can cause differences.
Review path-level diffs for private filenames before sharing an issue.
