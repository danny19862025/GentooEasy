# Gentoo Easy implementation plan

**Goal:** Turn the copied ArchEasy code into a Gentoo app. **Spec:** `../specs/2026-12-27-gentoo-easy-design.md`

**Architecture:** `scripts/portage_easy.py` owns everything Portage. The existing management helper launches it for read-only queries (JSON) and for approved terminal operations. GTK code only displays results.

**Constraints:** no root GUI; no `/etc/portage` write without approval and backup; tests never change the host.

**Review focus**
1. `package.use` is a plain file rather than a folder: keep the user's lines.
2. A package exists in both Gentoo and an overlay: install the one that was clicked.
3. Several slots installed (Python, kernels): clean only the exact unused versions.
4. Masked, unkeyworded or licence-blocked packages: say why, never fail silently.
5. `EMERGE_DEFAULT_OPTS` contains `--ask` or `--quiet`: previews must still work.

- [ ] 1. Portage helper with tests (`tests/portage_test.py`)
- [ ] 2. Search, results, queue and preview window
- [ ] 3. Installed page, removal and USE flags window
- [ ] 4. Updates, news, config files, cleanup
- [ ] 5. Gaming, Developer Tools, first-time setup
- [ ] 6. Remaining pages, export script, AppCleaner, ebuild, CI, docs
- [ ] 7. Full test run and a look at the real app
