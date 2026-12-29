# tmignore-blood

Keep Git-ignored files out of macOS Time Machine backups. Scan once or
watch your projects for changes. Use `check` to see whether Git, the local
cache, and Time Machine agree about a path.

This is a Blood port of [tmignore-rs 0.5.0](https://github.com/IohannRabeson/tmignore-rs/tree/0.5.0).
It uses macOS CoreServices and FSEvents and requires no Rust runtime.

## Benchmarks

Full scans of 60 local Git repositories on an Apple M1 Pro with 16 GB RAM.
All three tools found the same **1,260 exclusion paths**.

| Tool | Median wall time | Median peak RSS |
| --- | ---: | ---: |
| [tmignore 1.2.2](https://github.com/samuelmeuli/tmignore/tree/v1.2.2) (Swift, dry-run adaptation) | 6.619 s | 7.02 MiB |
| [tmignore-rs 0.5.0](https://github.com/IohannRabeson/tmignore-rs/tree/0.5.0) (Rust) | 0.718 s | 9.73 MiB |
| tmignore-blood 0.1.0 (Blood) | **0.279 s** | **6.12 MiB** |

On this fixture, Blood completed a full scan **23.7× faster than Swift**
and **2.57× faster than Rust**. These are medians of six runs per tool
with warm filesystem caches, no incremental index, and no Time Machine
writes. The original Swift tool has no dry-run command, so the benchmark
build skips applying the diff and saving the cache.

[Methodology, individual measurements, and reproduction steps](docs/benchmarks.md)

## Install on Apple Silicon

Download the `.tar.gz` archive and `SHA256SUMS.txt` from
[GitHub Releases](https://github.com/ferow2k/tmignore-blood/releases/latest).
In the directory containing both files:

```sh
shasum -a 256 -c SHA256SUMS.txt
mkdir -p ~/.local/bin
tar -xzf tmignore-blood-v0.1.0-macos-arm64.tar.gz -C ~/.local/bin tmignore-blood
~/.local/bin/tmignore-blood run --dry-run --details
```

The binary is not notarized. To build it yourself, follow the steps below.

## Build and try

Tested on Apple Silicon with macOS 15 or later. Install Apple's Command
Line Tools (`xcode-select --install`) and
[Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26).
Put `blood` on your `PATH` and run from the repository root:

```sh
make build
./tmignore-blood run --dry-run --details
./tmignore-blood check ./tmignore-blood
```

The default scan starts in your home directory. To limit the scan, pass
`--config FILE` with your own [configuration](#configuration).

**`run` without `--dry-run` changes real Time Machine exclusions.**
`monitor` performs an initial scan, then uses FSEvents to rescan affected
repositories and directories. Changes to the configuration trigger a full
scan. Stop the foreground monitor with Ctrl-C. The monitor waits during
backups; `run` and `reset` refuse changes while a backup is running.

## Switching from tmignore-rs

The two programs have independent caches but act on the same OS exclusions.
Stop the Rust monitor before switching. For a Homebrew installation:

```sh
brew services stop tmignore-rs
./tmignore-blood import --dry-run
./tmignore-blood import
./tmignore-blood run --dry-run --details
./tmignore-blood monitor
```

`import [FILE]` uses `/usr/bin/sqlite3` in read-only mode to copy the Rust
`paths` table from `~/Library/Caches/tmignore-rs/cache.db` to a new JSON
cache. It refuses to overwrite an existing cache. Import before the first
live run to take responsibility for the old exclusions. Otherwise, paths
already excluded by another tool are left alone. `reset` removes only
exclusions in this port's cache, including imported entries.

## Commands

| Command | Purpose |
| --- | --- |
| `run`, `monitor`, `reset` | Reconcile once, watch, or remove managed exclusions. Accept `--details` and `--dry-run`. |
| `run --dry-run -0` | Print all desired exclusion paths, NUL-delimited, for other tools. |
| `import [FILE]` | Copy tmignore-rs ownership records into a new cache. |
| `check PATH...` | Compare scan results, cached coverage and current macOS status. |
| `list [-0]` | Print managed paths, optionally NUL-delimited. |
| `stats size [-h]` | Logical file sizes in bytes or human-readable units. |
| `stats last-update` | Cache update time in UTC. |
| `path config`, `path cache` | Print storage locations. |

Override the config and cache using `--config FILE` and `--cache FILE`.
An explicit config must exist. `--cache` changes bookkeeping only, not the
system affected by real runs.

Like tmignore-rs, `run --dry-run` compares Git results against the cache
without querying Time Machine for every path. Add `--verify` to a dry run
to include repairs of missing exclusions and skip already excluded paths
owned by other tools. Live scans always perform these checks.

## Incremental runs

The first live `run` builds a discovery index next to the cache
(`cache.json.index`). Subsequent `run` commands replay macOS FSEvents since
the start of the previous scan. They recheck changed repositories and newly
created directories, and reuse Git results elsewhere. `--details` reports
the scan mode and how many roots were invalidated. `stats last-update`
tracks writes to the exclusion cache, not reads or index refreshes.

To benchmark without applying exclusions:

```sh
./tmignore-blood run --full --dry-run --update-index
./tmignore-blood run --dry-run --details
```

Ordinary dry runs read but never refresh the index. `--update-index` allows
the dry run to save discovery results and take the cache lock. It does not
update the managed exclusion list or change Time Machine. `monitor` keeps
its own live event stream and always starts with a full scan.

`run` always rescans nonlocal mounts (including OrbStack NFS), even when
FSEvents reports no changes. The discovery index stores local results only.
The ownership cache still records managed exclusions on every volume.
Network Git listings are read again to check for partial results. This
makes repeat scans slower when the search includes network mounts.
`monitor` refreshes the whole affected mount when notified of a change there.
Use `run --full` after changing external Git configuration.
A missing or invalid index, a reboot, changed
scan configuration, dropped events, or 24 hours since the last full scan
also trigger a full scan. The index is disposable; the cache records which
exclusions the tool owns.

## Configuration

On the first live run, `~/.config/tmignore-blood/config.json` is initialized
from `~/.config/tmignore-rs/config.json` if available. Otherwise it defaults
to the home directory with common media, Library, Downloads, Trash and
Applications folders skipped. Adapt [examples/config.json](examples/config.json)
to point at your projects:

```json
{
  "search_directories": ["~/Projects"],
  "ignored_directories": ["~/Projects/archive"],
  "whitelist_patterns": ["*.keep", "*/important.log"],
  "threads": 4,
  "debounce_duration": "2s"
}
```

Git provides `.gitignore`, global excludes, tracked-file and worktree
semantics. Glob patterns use macOS `fnmatch` on the absolute paths Git
returns. If Git reports an entire ignored directory, whitelist the directory
itself to keep its contents. Symlinks are skipped. `threads` bounds parallel
directory reads and Git commands (0 selects 16, maximum 64). Debounce supports seconds and
milliseconds up to 60 seconds.

This is a CLI port, not a binary or cache-format replacement. The cache lives
at `~/Library/Caches/tmignore-blood/cache.json`. There is no automatic import
from the older, pre-Rust `tmignore` JSON format or Homebrew service installer.
Logging goes to the terminal. An unreadable subtree or failed Git command
preserves previous managed paths under it; run with `--details` for diagnostics.

## Development

Run `make test` to build and check the CLI without changing backup exclusions.
See [CONTRIBUTING.md](CONTRIBUTING.md) for the source layout, live tests,
and comparison with tmignore-rs.

## License

[MIT](LICENSE). Based on the work of Samuel Meuli and Iohann Rabeson.
