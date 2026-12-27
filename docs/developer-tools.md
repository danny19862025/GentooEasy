# Developer tools

Pick a preset or tick tools, then click install. **Check** only reports what is installed.

- Tools and package names live in `data/developer-tools.json`.
- **Gentoo** is the usual source. VS Code and VSCodium are also on Flathub.
- **Codex** uses the official npm package by default. It installs into your home folder at a fixed version, with install scripts switched off. The Gentoo package is in the GURU overlay.
- **Rust** installs `dev-lang/rust-bin`. An existing `dev-lang/rust` counts as installed.
- If a tool is not in your repositories, the app says so and does not swap in something else.
- Services such as Docker and PostgreSQL are never started. User groups, shell settings and databases are not changed.

If a step fails, finished tools are kept and **Retry** continues with the rest.
