# Gentoo Easy design

**Why:** Gentoo beginners should be able to find, install and maintain software without learning Portage commands first. It does for Gentoo what ArchEasy does for Arch.

**Goals**
- One search across Gentoo packages, added overlays, Flatpak and GitHub overlays, showing whether a package is ready-made or built locally.
- Preview before every install, update or removal. Explain USE, keyword, licence and mask changes, ask first, and back up `/etc/portage` before writing.
- A USE flag page per package with descriptions and switches.
- Updates: sync, preview, update, config file review, unread news.
- Cleanup of unused packages and old downloads, with a preview.
- Gaming and Developer Tools using real Gentoo package names; Flatpak or "unavailable" where Gentoo has none.

**Non-goals:** installing Gentoo, building kernels, changing profiles, editing `make.conf`.

**Would be a failure:** changing `/etc/portage` or packages without approval, or running the interface as root.

**Constraints:** Rust, GTK4 and libadwaita. Completely separate from ArchEasy: own folder, name, logo, settings and Git history. Labelled unofficial. Nothing is published until Danny asks.

**Approaches**
1. *Separate app started from ArchEasy's code (chosen by Danny).* ArchEasy cannot break; shared fixes are made twice.
2. *One app for both distributions.* Fixes happen once, but ArchEasy needs reworking and Gentoo Easy would not be its own app.

**Builder's calls**
- Search and details use Portage's own Python API; plans come from `emerge --pretend`, never from guesses.
- Our settings live in a marked block, normally in `/etc/portage/package.*/zz-gentoo-easy`.
- Backups go to `/var/backups/gentoo-easy`, readable by root only.
- Package transactions run in the user's terminal; `emerge --ask` has the final say.
