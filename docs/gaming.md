# Gaming setup

Open **Gaming**, tick what you want and click **Install Gaming Essentials**. Every step shows what it does and waits for your approval. Answer Portage's questions in the response field.

The app takes a Gentoo package when a stable one is available in your repositories. Otherwise it uses Flathub. Tools that are not on Flathub install as a testing version, after you approve the setting.

| Choice | Gentoo package | Flathub |
| --- | --- | --- |
| Steam | `games-util/steam-launcher` (steam-overlay) | `com.valvesoftware.Steam` |
| Heroic | `games-util/heroic-bin` | `com.heroicgameslauncher.hgl` |
| Lutris | `games-util/lutris` | `net.lutris.Lutris` |
| Faugus Launcher | – | `io.github.Faugus.faugus-launcher` |
| MangoHud, GOverlay, UMU | `games-util/…` (GURU) | – |
| Gamescope | `gui-wm/gamescope` | – |
| GameMode | `games-util/gamemode` | – |
| Wine and Winetricks | `virtual/wine`, `app-emulation/winetricks` | – |
| Protontricks | `app-emulation/protontricks` | `com.github.Matoking.protontricks` |
| Vulkan | `dev-util/vulkan-tools`, `media-libs/vulkan-loader` | – |

If a tool is missing from your repositories, the others still install and the app tells you what was left out.

**Graphics drivers** are checked, never replaced. AMD and Intel need Mesa with the right `VIDEO_CARDS`; NVIDIA needs `x11-drivers/nvidia-drivers` or nouveau. The app does not switch on 32-bit libraries for the whole system. The Flatpak versions of Steam and Lutris bring their own.

Only 64-bit Intel and AMD computers are supported.
