# Development

| File | Job |
| --- | --- |
| `scripts/portage_easy.py` | Everything about Portage: search, previews, USE flags, updates, cleanup, writing settings |
| `src/portage.rs` | Search results, install preview and USE flag windows |
| `src/management.rs` | Starts the helpers for questions and terminal operations |
| `scripts/system-management.py`, `scripts/workbench.py` | Snapshots, logs, health, disks, network and other pages |
| `scripts/gaming.py`, `scripts/developer.py` | Setup pages, run without a terminal |

The helpers are built into the program. Read-only questions use Portage's Python API or `emerge --pretend`. Only `ROOT_WRITE` in `portage_easy.py` writes to `/etc/portage`.

## Checks

```sh
cargo test
```

```sh
cargo clippy --all-targets -- -D warnings
```

```sh
cargo fmt --all -- --check
```

```sh
for test in tests/*_test.py tests/{gaming,developer,snapshot,github_release}_smoke.py; do python3 "$test" & done; wait
```

`tests/native_ui_smoke.py` opens real windows with made-up answers, so run it in a nested or virtual screen. No test installs packages or changes `/etc/portage`. Tests that need a real package tree are skipped on other systems.

Real installs, removals and settings changes should be tried in a disposable Gentoo virtual machine before a release.
