# Packages, updates and recovery

## Search

Search looks at names and descriptions in every repository Portage knows. The first search after a sync reads all descriptions and saves them, so later ones are faster.

| Label | Meaning |
| --- | --- |
| Ready-made | Your binary package host has this version, so it is downloaded instead of built. |
| Prebuilt app | The package itself contains a finished program (`-bin`). |
| Built on this computer | Portage compiles it. Large programs can take a long time. |
| Testing version | Not marked stable yet. Installing it needs a keyword setting. |
| Blocked | Gentoo or an overlay masked it on purpose. |

Whether a ready-made package is really used also depends on your USE flags. The install preview shows the final answer.

## Install

The preview comes from `emerge --pretend`. If Portage needs settings, each one is listed with the package that asked for it. In the terminal you approve the settings, then Portage plans again and asks before it starts. Unblocking a masked package needs the word `UNMASK`.

Ready-made packages need `FEATURES="getbinpkg"`. See the [binary host guide](https://wiki.gentoo.org/wiki/Gentoo_Binary_Host_Quickstart).

## USE flags

The features button on a search result or installed package opens its USE flags. **Use default** forgets a choice you made in the app. Flags fixed by your profile are greyed out. After saving, the app offers to rebuild the package.

## Update

1. Optional Timeshift or Snapper snapshot. If it fails, the update stops.
2. `emaint sync --auto`
3. Unread news, if there is any
4. Preview, and settings if needed
5. `emerge --ask --verbose --update --deep --newuse @world`
6. `emerge --ask @preserved-rebuild`
7. Review of changed config files with `dispatch-conf`

Flatpak updates are a separate button.

## Clean up

**Find unused packages** uses `emerge --pretend --depclean`. Selected versions are checked again right before removal. Update first, otherwise Portage may refuse. **Clean old downloads** uses `eclean-dist`.

## Undo a settings change

Backups of `/etc/portage` are in `/var/backups/gentoo-easy`, newest last. To drop everything the app added, delete the `zz-gentoo-easy` files, or the lines between `# BEGIN Gentoo Easy` and `# END Gentoo Easy`.

## Snapshots and restores

Timeshift and Snapper are used when they are installed and suit your filesystem. Other systems can use the encrypted Restic file backup. Restoring the root filesystem and repairing a computer that does not start stay guided manual steps. Try them on a machine you can afford to lose first.

## Logs

Results are kept in `~/.local/state/gentooeasy/management`, readable only by you. Reports can contain file paths, network names and hardware details, so check them before sharing.
