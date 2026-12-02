# `eow-ps5-recomp`

[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Target: PlayStation 5 (RADV NAVI21)](https://img.shields.io/badge/Target-PS5%20Fat%2FSlim%2FPro%20(RADV%20NAVI21)-00439C.svg)](docs/ps5_vk_caps.json)
[![Title ID: PPSA99203](https://img.shields.io/badge/Title%20ID-PPSA99203-2ee6c5.svg)](port_config.json)

Native PlayStation 5 (Fat / Slim / Pro) static recompilation port of ***The Legend of Zelda: Echoes of Wisdom*** (`01008CF01BAAC000`, v1.0.0), built on the self-contained PS5 Homebrew SDK + Vulkan RADV NAVI21 pipeline and vendoring the minimal open-source C/Vulkan/Maxwell runtime from [`patrickksmdev/EoWRecomp`](https://github.com/patrickksmdev/EoWRecomp) (`v0.5.0`, MIT).

> **Legal Notice:** This repository contains **zero copyrighted game files, ROMs, ExeFS/RomFS dumps, decryption keys, or pre-translated shader binaries**. You must supply your own legally dumped copy of the game locally.

---

## Hardware Verification Status (`PPSA99203`)

- **Phase 0 Hardware & RADV Smoke (`PS5 13.590.001`):** **PASS**
  - `PlayStation 5 GPU (RADV NAVI21)` (`api 1.4.354`, `221` device extensions)
  - `DMEM`: `11,712 MiB` total (`11,706 MiB` contiguous free), `FMEM`: `1,000 MiB` free
  - `UMA_ZERO_COPY_OK` (`16 KiB` alignment, `VK_EXT_external_memory_host`)
  - `VK_KHR_display` + DualSense `libScePad` + `libSceAudioOut` verified
- **Phase 1 & 2 Runtime Cross-Compile & FSELF Link:** **PASS**
  - Full `EoWRecomp` Horizon/NVN/Vulkan/Maxwell runtime + PS5 platform layer (`libeowrt_ps5.a`, 53 TUs) compiles cleanly with `clang -target x86_64-sie-ps5 -march=znver2`
  - Signed PS5 FSELF link-check (`eboot.bin`, `18.41 MiB`, `0` unresolved dynamic imports, `integrity: valid`)

---

## Disk Space Requirements

| Stage / Location | Estimated Size | Notes |
|---|---|---|
| Local Git clone (`eow-ps5-recomp`) | ~15 MiB | Self-contained upstream subset + tools (PS5 SDK external) |
| External PS5 SDK (`third_party/ps5-sdk`) | ~1.8 GiB | Shared toolchain (`clang`, `ld.lld`, `ps5-native-tool`, RADV libs) |
| User's decrypted game dump (external) | ~8.1 GiB | `exefs/` (~41 MiB) + `romfs/` (~8.03 GiB, 10,963 files) |
| Build scratch (`.work/` / generated C + `.o`) | ~3.5 GiB | Isolated in `<out_dir>/.work` (zero `$HOME` clutter) |
| Optional `.ffpkg` UFS2 image (`PPSA99203.ffpkg`) | ~8.5 GiB | Single-file ShadowMountPlus package (`tools/ufs2tool/`) |
| PS5 Storage (`/mnt/ext1` or `/data`) | ~8.5 GiB | Supports M.2 NVMe (`/mnt/ext1`), USB, or internal `/data` |

---

## Quickstart (Linux `x86_64`)

1. **Link or set up the PS5 SDK** (see [docs/PS5_SDK_SETUP.md](docs/PS5_SDK_SETUP.md)):
   ```bash
   python3 scripts/setup_ps5_sdk.py --sdk-src /path/to/ps5-kit
   ```
2. **Verify local tests & PS5 runtime FSELF link (no game files required):**
   ```bash
   pytest -q
   python3 scripts/build_smoke_ps5.py
   python3 scripts/build_port_ps5.py --runtime-link-check --mode vulkan
   ```
3. **Launch the Desktop Builder GUI (`PS5EowBuilder`) or CLI:**
   ```bash
   python3 -m builder.gui
   # or CLI:
   python3 -m builder.cli --help
   ```

---

## License & Credits

- Licensed under **`GPL-3.0-or-later`** ([LICENSE](LICENSE) · [CREDITS.md](CREDITS.md)).
- Upstream open-source static recompiler & NVN/Vulkan runtime: [`patrickksmdev/EoWRecomp`](https://github.com/patrickksmdev/EoWRecomp) (MIT), [`Nycolazs/EoWRecomp`](https://github.com/Nycolazs/EoWRecomp), and [`peiikai/LASRecomp`](https://github.com/peiikai/LASRecomp).
