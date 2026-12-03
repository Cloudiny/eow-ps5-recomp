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


def test_ffpkg_stages_eow_complete_tree(tmp_path: Path, monkeypatch) -> None:
    import subprocess
    from builder import INI_NAME, ffpkg

    assert INI_NAME == "eowrecomp.ini"

    title_dir = tmp_path / "Out-PS5"
    (title_dir / "sce_module").mkdir(parents=True)
    (title_dir / "sce_sys").mkdir(parents=True)
    (title_dir / "shader-cache").mkdir(parents=True)
    (title_dir / "romfs-patches-ps" / "region_common" / "ui").mkdir(parents=True)

    (title_dir / "eboot.bin").write_bytes(b"ELF")
    (title_dir / "sce_module" / "libc.prx").write_bytes(b"PRX")
    (title_dir / "DejaVuSans.ttf").write_bytes(b"TTF")
    (title_dir / "ps5_output_res.txt").write_text("1440\n", encoding="utf-8")
    (title_dir / INI_NAME).write_text("xlate = listen://0.0.0.0:1234\nresolution = native\n", encoding="utf-8")
    (title_dir / "sce_sys" / "param.json").write_text('{"titleId":"PPSA99203"}', encoding="utf-8")
    (title_dir / "sce_sys" / "icon0.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (title_dir / "sce_sys" / "pic0.dds").write_bytes(b"DDS ")
    (title_dir / "sce_sys" / "pic1.dds").write_bytes(b"DDS ")
    (title_dir / "shader-cache" / "shader-cache.pack").write_bytes(b"EOWS" + b"\x00" * 32)
    (title_dir / "romfs-patches-ps" / "region_common" / "ui" / "Keep.arc").write_bytes(b"SARC")

    game_dir = tmp_path / "game"
    (game_dir / "exefs").mkdir(parents=True)
    (game_dir / "romfs" / "region_common").mkdir(parents=True)
    (game_dir / "exefs" / "main").write_bytes(b"NSO0")
    (game_dir / "romfs" / "region_common" / "dummy.bin").write_bytes(b"DATA")

    fake_dll = tmp_path / "UFS2Tool.dll"
    fake_dll.write_bytes(b"MZ")

    staged_files: set[str] = set()

    def _fake_run(cmd, **kwargs):
        if "newfs" in cmd:
            stage_dir = Path(cmd[cmd.index("-D") + 1])
            for p in stage_dir.rglob("*"):
                if p.is_file():
                    staged_files.add(p.relative_to(stage_dir).as_posix())
            out_tmp = Path(cmd[-1])
            out_tmp.write_bytes(b"UFS2")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="***** FILE SYSTEM IS CLEAN *****\nis clean\n", stderr="")

    monkeypatch.setattr(ffpkg.shutil, "which", lambda _name: "/usr/bin/dotnet")
    monkeypatch.setattr(ffpkg.subprocess, "run", _fake_run)

    out_ffpkg = tmp_path / "PPSA99203.ffpkg"
    res = ffpkg.build_ffpkg(
        title_dir,
        game_dir=game_dir,
        out_ffpkg=out_ffpkg,
        ufs2tool_dll=fake_dll,
    )
    assert res == out_ffpkg and out_ffpkg.is_file()
    for expected in (
        "eboot.bin",
        "sce_module/libc.prx",
        "DejaVuSans.ttf",
        "ps5_output_res.txt",
        "eowrecomp.ini",
        "sce_sys/param.json",
        "sce_sys/icon0.png",
        "sce_sys/pic0.dds",
        "sce_sys/pic1.dds",
        "shader-cache/shader-cache.pack",
        "romfs-patches-ps/region_common/ui/Keep.arc",
        "game/exefs/main",
        "game/romfs/region_common/dummy.bin",
    ):
        assert expected in staged_files, f"Missing {expected} in staged .ffpkg tree: {sorted(staged_files)}"


def test_artwork_dual_cover_and_logo_builds_clean_icon(tmp_path: Path) -> None:
    from PIL import Image
    from builder.artwork import ArtworkOptions, compose_custom_artwork

    cover = tmp_path / "cover.png"
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (640, 360), (200, 40, 40, 255)).save(cover)
    Image.new("RGBA", (256, 128), (255, 220, 80, 255)).save(logo)

    out = compose_custom_artwork(tmp_path / "sce_sys", ArtworkOptions(cover_image=cover, logo_image=logo))
    assert set(out.keys()) == {"icon0.png", "pic0.png", "pic1.png"}
    icon = Image.open(out["icon0.png"])
    assert icon.size == (512, 512)
    # Corner pixel of icon0 should come from the royal indigo gradient, not the red cover.
    r, g, b, _ = icon.getpixel((4, 4))
    assert b > r and r < 40


def test_cli_supports_build_ffpkg_and_eow_defaults() -> None:
    args = cli.build_arg_parser().parse_args(["--build-ffpkg", "--ffpkg-out", "/tmp/test.ffpkg"])
    assert args.build_ffpkg is True
    assert args.ffpkg_out == Path("/tmp/test.ffpkg")
    assert args.res == "1920x1080"
    assert args.frame_gen == "off"
