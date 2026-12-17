# `eow-ps5-recomp`

[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Target: PlayStation 5 (RADV NAVI21)](https://img.shields.io/badge/Target-PS5%20Fat%2FSlim%2FPro%20(RADV%20NAVI21)-00439C.svg)](docs/ps5_vk_caps.json)
[![Title ID: PPSA99203](https://img.shields.io/badge/Title%20ID-PPSA99203-2ee6c5.svg)](port_config.json)

Native PlayStation 5 (Fat / Slim / Pro) static recompilation port of ***The Legend of Zelda: Echoes of Wisdom*** (`01008CF01BAAC000`, v1.0.0), built on the self-contained PS5 Homebrew SDK + Vulkan RADV NAVI21 pipeline and vendoring the open-source C/Vulkan/Maxwell runtime from [`patrickksmdev/EoWRecomp`](https://github.com/patrickksmdev/EoWRecomp) (`v0.5.0`, MIT).

> **Legal Notice:** This repository contains **zero copyrighted game files, ROMs, ExeFS/RomFS dumps, decryption keys, game artwork, or pre-translated shader binaries**. You must supply your own legally dumped copy of the game locally.

---

## Quick Start — Desktop Builder (Windows 10/11 & Linux)

- **Windows 10 / 11:** Download and launch **[`PS5RecompHub` (`Cloudiny/ps5-recomp-windows`)](https://github.com/Cloudiny/ps5-recomp-windows/releases)** (one universal offline WSL2 + `ps5-kit-v1` hub for all Cloudiny PS5 ports), select **`PPSA99203` — The Legend of Zelda: Echoes of Wisdom**, and click **Launch →**.
- **Linux (`x86_64`):** Download **`PS5EowBuilder-v0.1.6-linux-x64.AppImage`** from [Releases](https://github.com/Cloudiny/eow-ps5-recomp/releases) (or launch it through [`PS5RecompHub`](https://github.com/Cloudiny/ps5-recomp-windows/releases)).

> **ES:** En **Windows 10/11**, usa el hub universal **[`PS5RecompHub`](https://github.com/Cloudiny/ps5-recomp-windows/releases)**, elige **`PPSA99203`** y haz clic en **Launch →** (descarga y verifica por SHA-256 el `.AppImage` de este repositorio automáticamente). En **Linux**, ejecuta directamente el `.AppImage` de [Releases](https://github.com/Cloudiny/eow-ps5-recomp/releases) o ábrelo desde el mismo hub.

---

## Current Status & Features (`PPSA99203`)

- **Real PS5 Hardware Performance:** Locked **59.9 FPS median** (**59.7 FPS average**) at **1440p (`2560×1440`)**, verified continuously for **~35 minutes** (`128,011` frames, `0` crashes, `0` VFS/CPU stalls) on PlayStation 5 (`RADV NAVI21`, Vulkan `1.4.354`, `UMA_ZERO_COPY_OK`).
- **Display & Post-Processing:**
  - Native HDMI output selector: **1080p** (recommended default), **1440p** (experimental), and **4K `3840×2160`** (experimental) via `VK_KHR_display`.
  - Precompiled built-in Vulkan SPIR-V shaders (all 34 present/clear/post shaders embedded in `eboot.bin`) for **AMD FSR 1** (`EASU` + `RCAS`) and **SMAA 1x**.
  - `SHADER_SMART` default pipeline compilation with **4 background RADV workers** + offline pre-warmed `shader-cache.pack`.
- **Native PS5 Integration:**
  - Real **1080p VP9 WebM** cutscene & title video playback (`libavcodec` multi-threaded VP9 decoder + BT.709 `I420 → RGBA` upload).
  - Non-destructive **PlayStation DualSense button prompts** (`○ ✕ △ □ L1 R1 L2 R2 Options Touchpad`) generated locally from your own RomFS (`Keep.arc`, `GameMain.arc`, `Pictogram.bffnt`).
  - DualSense `libScePad` input, `libSceAudioOut` audio, and per-user isolated save directories (`/saves/user_<uid>/`).
  - Full **all-in-one `.ffpkg` (UFS2)** packaging for **ShadowMountPlus** as well as save-safe incremental FTP deployment.

### In-Game PS5 Controls & Diagnostics

| Shortcut / File | Action |
|---|---|
| `L1 + R1 + Options` | Open / close the in-game PS5 ImGui configuration menu (HDMI resolution, FSR 1 / SMAA 1x, shader mode, safe 2-step exit) |
| `L3 + R3` | Toggle the bottom-left Tri-Rod FPS & live swapchain resolution HUD |
| `/data/eow-ps5/logs/eow.log` | Lightweight 2-second heartbeat telemetry (`presents`, `fps`, `sleep`, `stage`) |
| `<data_root>/verbose.flag` | Optional empty flag file to capture full `stderr` output into `/data/eow-ps5/logs/verbose.log` |

---

## Development Background

- **Development Phase:** This port was bootstrapped using a private internal PS5 Switch-recompilation porting template (not published) and then extended specifically for *Echoes of Wisdom*'s `EoWRecomp` runtime, Maxwell/Vulkan shader pipeline, VP9 WebM playback, DualSense UI overlays, and all-in-one `.ffpkg` packaging.
- **Platform Support & Contributing:** This port ships **one Linux `.AppImage`** that powers **both Linux `x86_64` (natively) and Windows 10/11** via the shared universal offline runner **[`Cloudiny/ps5-recomp-windows`](https://github.com/Cloudiny/ps5-recomp-windows)** (`PS5RecompHub`). Contributors and pull requests (gameplay fixes, v1.1.0+ compatibility, or shader improvements) are welcome.

---

> [!TIP]
> ### 💙 Enjoying the port?
>
> If you've gotten some enjoyment out of this project, voluntary tips are always appreciated. Every bit helps support ongoing open-source PS5 homebrew and porting work — thank you!
>
> [![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/Cloudiny)

---

## Required Software (Linux `x86_64`)

### 1. System Packages

| Tool / Library | Purpose |
|---|---|
| **Python 3.10+** (`python3`, `venv`, `pip`) | Builder GUI/CLI, RomFS/prompt generators, test suite |
| **Clang** (`clang`) | Host compiler for offline SPIR-V pre-warming & built-in shader generator |
| **Ninja** (`ninja`) | Parallel compilation of lifted game chunks |
| **libshaderc** (`shaderc` / `libshaderc_shared`) | Compiles the 34 built-in Vulkan GLSL shaders (FSR 1, SMAA 1x, present) into SPIR-V at build time |
| **DejaVu Sans font** (`DejaVuSans.ttf`, `DejaVuSans-Bold.ttf`) | Bundled for the PS5 ImGui overlay and DualSense glyph rendering |
| **.NET Runtime / SDK** (`dotnet`, .NET 8/9/10) | Required to run bundled `tools/ufs2tool/UFS2Tool.dll` for `.ffpkg` UFS2 packaging |
| **curl** & **git** | Fetching the PS5 SDK and `appimagetool` |
| **appimagetool** (`appimagetool` on `PATH` or `~/.local/bin/appimagetool`) | Required only when building the standalone `.AppImage` |

**Quick install examples:**

```bash
# Arch Linux / CachyOS / SteamOS
sudo pacman -S --needed python clang ninja shaderc ttf-dejavu dotnet-runtime curl git

# Debian / Ubuntu
sudo apt-get install -y python3 python3-venv python3-pip clang ninja-build libshaderc-dev fonts-dejavu-core dotnet-runtime-8.0 curl git

# Fedora
sudo dnf install -y python3 clang ninja-build libshaderc-devel dejavu-sans-fonts dotnet-runtime-8.0 curl git
```

### 2. Python Dependencies (`requirements.txt`)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

`requirements.txt` installs:
- `PyQt6>=6.5` (Desktop GUI)
- `Pillow>=10.0` (Artwork compositor & DualSense button prompt rendering)
- `pytest>=8.0` (Unit test suite)
- `zstandard>=0.22` & `lz4>=4.0` (Archive/RomFS decompression)
- `unicorn>=2.0` & `capstone>=5.0` (ARM64 static lifting via `third_party/upstream/tools/gen.py`; bundled inside the AppImage automatically)

### 3. External PS5 Homebrew SDK (`third_party/ps5-sdk`)

Link an existing local PS5 SDK checkout or download it automatically (see [docs/PS5_SDK_SETUP.md](docs/PS5_SDK_SETUP.md)):

```bash
# Option A: Link an existing local PS5 SDK
python3 scripts/setup_ps5_sdk.py --sdk-src /path/to/ps5-kit

# Option B: Download automatically into third_party/ps5-sdk
python3 scripts/setup_ps5_sdk.py --download
```

---

## Disk Space Requirements

| Stage / Location | Estimated Size | Notes |
|---|---|---|
| Local Git clone (`eow-ps5-recomp`) | ~15 MiB | Self-contained upstream runtime + tools (PS5 SDK external) |
| External PS5 SDK (`third_party/ps5-sdk`) | ~1.8 GiB | Shared toolchain (`clang`, `ld.lld`, `ps5-native-tool`, RADV libs) |
| User's decrypted game dump (external) | ~8.1 GiB | `exefs/` (~41 MiB) + `romfs/` (~8.03 GiB, 10,963 files) |
| Build scratch (`.work/` / generated C + `.o`) | ~3.5 GiB | Isolated in `<out_dir>/.work` (zero `$HOME` clutter) |
| Optional `.ffpkg` UFS2 image (`PPSA99203.ffpkg`) | ~12.0 GiB | All-in-one ShadowMountPlus image (includes `eboot.bin`, `game/`, `shader-cache.pack`, `romfs-patches-ps/`) |
| PS5 Storage (`/mnt/ext1` or `/data`) | ~11–12 GiB | Supports M.2 NVMe (`/mnt/ext1`), USB (`/mnt/usb0`), or internal `/data` |

---

## Building the Linux AppImage (`PS5EowBuilder`)

The AppImage bundles the GUI (`PyQt6`), CLI, EoW build/prompt scripts, vendored `EoWRecomp` runtime, isolated PS5 headers, and `UFS2Tool.dll` — with **zero copyrighted game files or keys** (enforced by `assert_appdir_clean()`).

> **Important (`--bundle-sdk`):** Always pass **`--bundle-sdk`** when building the AppImage so the PS5 Homebrew SDK (`third_party/ps5-sdk`) is embedded inside the AppImage. Without `--bundle-sdk`, the AppImage will require `third_party/ps5-sdk` (or `EOW_PS5_SDK_SRC`) to already exist on the host machine.

### Option 1: One-Command Reproducible Bootstrap (Recommended)

`scripts/build_reproducible_appimage.sh` verifies/downloads the PS5 SDK, sets up Python dependencies, downloads `appimagetool` if missing, runs `pytest -q`, and builds the self-contained AppImage with the PS5 SDK bundled:

```bash
./scripts/build_reproducible_appimage.sh --bundle-sdk
```

### Option 2: Manual Step-by-Step Build

1. **Install `appimagetool`** (if not already installed on `PATH` or `~/.local/bin/appimagetool`):
   ```bash
   mkdir -p ~/.local/bin
   curl -fL "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage" \
       -o ~/.local/bin/appimagetool
   chmod +x ~/.local/bin/appimagetool
   ```
2. **Run the test suite:**
   ```bash
   pytest -q
   ```
3. **Package the standalone AppImage with the PS5 SDK bundled:**
   ```bash
   python3 scripts/make_appimage.py --bundle-sdk
   ```
   Optional flags:
   - `--bundle-sdk`: **(Recommended)** embed `third_party/ps5-sdk` inside the AppImage so it works completely standalone without an external SDK checkout.
   - `--stage-only`: stage `build/AppDir` without invoking `appimagetool`.
   - `--out <path>`: write the `.AppImage` (and `.sha256`) to a custom path.

Output:
- `out/PS5EowBuilder-v0.1.6-linux-x64.AppImage`
- `out/PS5EowBuilder-v0.1.6-linux-x64.AppImage.sha256`

---

## Using the Builder (Linux `.AppImage` & Windows 10/11 via `PS5RecompHub`)

### Windows 10 / 11 (Recommended — Universal Hub)

This port no longer distributes a separate heavy Windows ZIP per game. Instead, **all Cloudiny PS5 ports share a single offline Windows 10/11 hub**:

1. Enable **WSL2** (one-time setup): open **PowerShell as Administrator**, run `wsl --install --no-distribution`, and reboot if prompted.
2. Download and launch **[`PS5RecompHub` (`Cloudiny/ps5-recomp-windows`)](https://github.com/Cloudiny/ps5-recomp-windows/releases)** (installs once with embedded Python/PyQt6, a single shared `PS5RecompHub-v2` Ubuntu 24.04 WSL2 distro, and verified `ps5-kit-v1` SDK).
3. Select **`PPSA99203` — The Legend of Zelda: Echoes of Wisdom** and click **Launch →**. `PS5RecompHub` automatically downloads and SHA-256-verifies this repository's `.AppImage` and opens the native `PS5EowBuilder` GUI on Windows with 100% Linux feature parity.

> **ES:** En **Windows 10/11** ya no se distribuye un ZIP pesado por juego: usa el hub universal **[`Cloudiny/ps5-recomp-windows`](https://github.com/Cloudiny/ps5-recomp-windows)** (`PS5RecompHub`), selecciona **`PPSA99203`** y presiona **Launch →** (descarga y verifica por SHA-256 el `.AppImage` de este repo automáticamente). En **Linux**, ejecuta el `.AppImage` directamente o desde el mismo hub.

### Launch Desktop GUI (Linux `x86_64`, Bilingual EN/ES)

```bash
# From the AppImage
./out/PS5EowBuilder-v0.1.6-linux-x64.AppImage

# Or directly from source
python3 -m builder.gui
```

### CLI Examples

```bash
# Check local environment & dependencies
./out/PS5EowBuilder-v0.1.6-linux-x64.AppImage --check

# Full build from your decrypted game dump (extracted exefs/ + romfs/ folder or decrypted archive)
./out/PS5EowBuilder-v0.1.6-linux-x64.AppImage \
    --build \
    --game-dir "/path/to/EchoesOfWisdom" \
    --title-dir "/path/to/Out-PS5" \
    --storage /mnt/ext1 \
    --res 1920x1080

# Pack an all-in-one ShadowMountPlus .ffpkg (verified with fsck_ufs -nf)
./out/PS5EowBuilder-v0.1.6-linux-x64.AppImage \
    --build-ffpkg \
    --game-dir "/path/to/EchoesOfWisdom" \
    --title-dir "/path/to/Out-PS5" \
    --ffpkg-out "/path/to/PPSA99203.ffpkg"

# Or deploy directly to your PS5 over passive FTP (save-safe: never touches saves/)
./out/PS5EowBuilder-v0.1.6-linux-x64.AppImage \
    --deploy-ftp <PS5_IP> \
    --title-dir "/path/to/Out-PS5" \
    --storage /mnt/ext1
```

### Direct Script Verification (No Game Files Required)

```bash
pytest -q
python3 scripts/build_smoke_ps5.py
python3 scripts/build_port_ps5.py --runtime-link-check --mode vulkan
```

---

## Licensing & Attribution

- PS5 platform layer, in-game overlay, Desktop Builder GUI, and packaging scripts are licensed under **`GPL-3.0-or-later`** ([LICENSE](LICENSE)) with **GPLv3 Section 7(b) Author Attribution** ([NOTICE](NOTICE)): the brief PS5 startup boot toast (`PS5 PORT // GITHUB.COM/CLOUDINY`), the in-game PS5 Settings menu credit (`github.com/Cloudiny`), and Builder repository attribution are designated as *Appropriate Legal Notices* and must be preserved in redistributed or modified builds.
- Upstream open-source static recompiler & NVN/Vulkan runtime: [`patrickksmdev/EoWRecomp`](https://github.com/patrickksmdev/EoWRecomp) (MIT), [`Nycolazs/EoWRecomp`](https://github.com/Nycolazs/EoWRecomp), and [`peiikai/LASRecomp`](https://github.com/peiikai/LASRecomp); see [CREDITS.md](CREDITS.md).
- All-in-one UFS2 `.ffpkg` packaging powered by BSD-2-Clause `UFS2Tool` (`tools/ufs2tool/`).
