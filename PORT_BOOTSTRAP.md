# The Legend of Zelda: Echoes of Wisdom — PS5 Port Bootstrap (`PPSA99203`)

- **Slug:** `eow` | **Scenario:** `monolithic_platform`
- **Builder App:** `PS5EowBuilder` (`EOW_*` env vars)
- **Remote Data Root:** `<storage>/eow-ps5/` (`/data`, `/mnt/ext1`, `/mnt/ext0`, `/mnt/usb0`)
- **Remote Title Root:** `<storage>/homebrew/PPSA99203/`
- **Runtime INI:** `eow.ini` | **CODE_BASE:** `0x40000000` | **FMEM:** `1024 MiB`
- **Playbook:** [docs/GOLDEN_RULE.es.md](docs/GOLDEN_RULE.es.md) · [docs/GOLDEN_RULE.md](docs/GOLDEN_RULE.md)

## First Steps
1. Run `python3 scripts/preflight_audit.py <dump-folder-or-file>` (works standalone on `.nup`/`.nx`/`.zip`).
2. Verify local tests immediately: `pytest -q`.
3. Link the PS5 SDK via `python3 scripts/setup_ps5_sdk.py --sdk-src <path-to-ps5-sdk>`.
4. Build & deploy (`python3 -m builder.cli --build --deploy-ftp <PS5_IP> --storage /mnt/ext1`).
5. Run autonomous testing with `scripts/ps5_test_harness.py` following Phases 0 -> 5 in `docs/GOLDEN_RULE.md`.
