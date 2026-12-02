# eow-ps5-recomp — Unit tests for EoWRecomp PS5 codegen/ninja pipeline and upstream self-containment.
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import build_port_ps5  # noqa: E402
import build_runtime_ps5  # noqa: E402
from builder import cli  # noqa: E402


def test_vendored_upstream_takes_priority() -> None:
    expected = (PROJECT_ROOT / "third_party" / "upstream").resolve()
    assert expected.is_dir()
    assert build_runtime_ps5.UPSTREAM_ROOT.resolve() == expected
    assert build_port_ps5.UPSTREAM_ROOT.resolve() == expected
    assert cli.UPSTREAM_ROOT.resolve() == expected


def test_eow_modules_match_upstream_modules_h() -> None:
    modules_h = (PROJECT_ROOT / "third_party" / "upstream" / "runtime" / "modules.h").read_text(encoding="utf-8")
    parsed = tuple(
        (m.group(1), int(m.group(2), 16))
        for m in re.finditer(r"X\(\s*([a-z0-9_]+)\s*,\s*(0x[0-9A-Fa-f]+)ull\s*\)", modules_h)
    )
    assert parsed == build_port_ps5.EOW_MODULES


def test_build_eow_ninja_emits_valid_rules(tmp_path: Path) -> None:
    gen_dir = tmp_path / "generated"
    mod_dir = gen_dir / "main"
    mod_dir.mkdir(parents=True)
    chunk = mod_dir / "chunk_000.c"
    chunk.write_text("void f_7000000000(void) {}\n", encoding="utf-8")
    main_obj = tmp_path / "eow_main_vulkan.o"

    ninja_text, objs, gamelib_id = build_port_ps5.build_eow_ninja(
        gen_dir=gen_dir,
        build_dir=tmp_path / "build",
        mods={"main": [chunk]},
        main_obj=main_obj,
        pool_depth=4,
        target_flags=["-target", "x86_64-sie-ps5"],
        staged_headers_dir=tmp_path / "headers",
        clang_path=Path("/usr/bin/clang"),
    )
    assert len(gamelib_id) == 16
    assert "rule cc_gen" in ninja_text
    assert "rule cc_entry" in ninja_text
    assert "gamelib_entry.c" in ninja_text
    assert main_obj in objs
    assert len(objs) == 3  # main_obj + chunk_000.o + gamelib_entry.o
