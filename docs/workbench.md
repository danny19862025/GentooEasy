# Other tools

These pages help you look at and look after an installed Gentoo desktop. They work with OpenRC and systemd. A missing tool is reported, never guessed.

| Page | What it does | What it leaves to you |
| --- | --- | --- |
| System Health | Live graphs, processes, services, warnings, report export | Graphs only show what your hardware reports |
| Desktop Customisation | Opens your desktop's own settings; GNOME colour presets with undo | Other desktops' presets |
| System Rescue | Collects boot, fstab, kernel and disk facts; step-by-step guide | Repairing the bootloader, disks or encryption |
| Disk Manager | Drives, space, SMART and TRIM information | Formatting and partitioning |
| Network & Security | Connections, firewall, open ports, SSH checks | Changing firewall or SSH rules |
| Laptop Optimisation | Battery, power profiles and brightness | Charge limits and lid settings |
| Creator Studio | Checklist for video, graphics, audio, 3D and photo apps | – |
| Migration & Dotfiles | Saves chosen text configs and package lists in one private file | Copying files into place on the new computer |

## Good to know

- Only one package operation from the app runs at a time. Portage also keeps its own locks.
- A 2 GiB free-space check runs before package operations. Large programs need much more while they are being built.
- Migration files refuse content that looks like a password or key. The check can miss some, so review files before sharing them.
- Log entries marked as interrupted mean the result is unknown. Check `/var/log/emerge.log`.
