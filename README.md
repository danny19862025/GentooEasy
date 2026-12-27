<p align="center">
  <a href="https://danny19862025.github.io/GentooEasy/">
    <img src="assets/gentooeasy.svg" alt="Gentoo Easy logo" width="96" height="96" />
  </a>
</p>
<h1 align="center">Gentoo Easy</h1>

<p align="center">
  <a href="https://danny19862025.github.io/GentooEasy/"><strong>Visit the Gentoo Easy Website</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="https://github.com/danny19862025/GentooEasy/releases"><strong>Releases</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#install"><strong>Install</strong></a>
</p>

A beginner-friendly desktop app for finding, installing and looking after software on Gentoo Linux. It is built with Rust, GTK4 and libadwaita.

**This is an unofficial app. It is not made or endorsed by the Gentoo Foundation.**

**This is an early version.** Searching and previews have been tested on a real Gentoo system. Real installs, updates, removals and changes to `/etc/portage` have not been tested yet. Try it on a test computer or virtual machine first, and read each preview before you say yes. Please [report problems](https://github.com/danny19862025/GentooEasy/issues).

## Screenshots

<p align="center"><img src="docs/images/home.png" alt="Gentoo Easy home page with the search box, the list of pages and the main buttons" width="800" /></p>

<p align="center"><img src="docs/images/search.png" alt="Search results for mpv, each saying whether it is ready-made or gets built on this computer" width="800" /></p>

| See what will change before you install | Choose optional features (USE flags) |
| --- | --- |
| <img src="docs/images/preview.png" alt="Install preview listing two packages and a setting that needs your OK" width="400" /> | <img src="docs/images/features.png" alt="Feature switches for the mpv video player, each with a short description" width="400" /> |

## What it does

- **Search** Gentoo packages, overlays, Flatpak and GitHub together. Each result says whether it is ready-made or gets built on your computer, and whether anything holds it back.
- **See what will change before you install.** The preview lists every package. If Portage needs a setting, such as a USE flag, a testing version or a licence, the app explains it and asks first.
- **Choose optional features** (USE flags) with switches and plain descriptions.
- **Update** in one flow: refresh the package lists, show unread Gentoo news, preview, update, then review changed config files.
- **Clean up** unused packages and old source downloads, with a list to check first.
- **Set up gaming and developer tools** from checklists.
- **Extras:** backups and snapshots, config presets, Fastfetch designer, hardware and driver report, app leftovers cleaner, Flatpak permissions, disk, network and laptop tools.

## What it changes on your system

The app itself never runs as root. Changes run in a terminal window, or through your desktop's password prompt on the Gaming and Developer pages, and always ask first.

Portage settings are only written after you say yes. `/etc/portage` is backed up to `/var/backups/gentoo-easy` each time. Settings go into files called `zz-gentoo-easy`. If you use a single file, such as `/etc/portage/package.use`, they go into a marked section of it and your own lines stay as they are.

## Install

You need a Gentoo desktop with GTK 4.10 or newer, libadwaita 1.2 or newer, Python 3, `sudo`, and one of these terminals: Ghostty, foot, Alacritty, WezTerm, Konsole, Kitty, GNOME Terminal, Xfce Terminal or xterm.

### Ready-made program (64-bit Intel or AMD)

1. Install what the app needs:

   ```sh
   sudo emerge --ask --noreplace gui-libs/gtk gui-libs/libadwaita media-libs/fontconfig net-misc/curl sys-auth/polkit
   ```

2. Download the `.tar.gz` file from the [latest release](https://github.com/danny19862025/GentooEasy/releases), unpack it, open a terminal in the unpacked folder and run:

   ```sh
   install -Dm755 gentooeasy ~/.local/bin/gentooeasy
   ```

   ```sh
   bash scripts/install-desktop.sh
   ```

3. Open **Gentoo Easy** from your app menu and click **Setup Gentoo Easy**. It offers the tools the app uses, the GURU overlay and Flathub. Each step asks first.

### Build it yourself

1. Install what the build needs:

   ```sh
   sudo emerge --ask --noreplace gui-libs/gtk gui-libs/libadwaita net-misc/curl sys-auth/polkit dev-vcs/git dev-lang/rust-bin
   ```

2. Download the code, then build and install it for your user:

   ```sh
   git clone https://github.com/danny19862025/GentooEasy.git
   ```

   ```sh
   cd GentooEasy
   ```

   ```sh
   cargo install --path . --locked
   ```

   ```sh
   bash scripts/install-desktop.sh
   ```

3. Open it and run the setup, as in step 3 above.

There is also a [live ebuild](packaging/overlay/app-portage/gentoo-easy/gentoo-easy-9999.ebuild) for a local overlay. It always builds the newest code from GitHub.

### Remove it

```sh
rm -f ~/.cargo/bin/gentooeasy ~/.local/bin/gentooeasy ~/.local/share/applications/gentooeasy.desktop ~/.local/share/icons/hicolor/scalable/apps/gentooeasy.svg
```

Your settings stay in `~/.config/gentooeasy`.

## Guides

- [Packages, updates and recovery](docs/system-management.md)
- [Gaming setup](docs/gaming.md)
- [Developer tools](docs/developer-tools.md)
- [Backups, cloud storage and transfer](docs/backups.md)
- [Config presets](docs/configs.md)
- [Install from GitHub releases](docs/github-releases.md)
- [Other tools](docs/workbench.md)
- [Ask AI](docs/ask-ai.md)
- [Development and tests](docs/development.md)

## Licence

[MIT](LICENSE). Gentoo is a trademark of the Gentoo Foundation, Inc. The app logo is a redrawn version of the Gentoo logo, which belongs to the Gentoo Foundation and is not covered by the MIT licence.
