"""Regression tests for Windows WSL2 backend routing (fixes GitHub issue #1)."""
from __future__ import annotations

from pathlib import Path

from builder import wsl_backend, wsl_entry, wsl_supervisor
from scripts import prepare_private_wsl_image


def test_wsl_backend_constants_for_eow() -> None:
    assert wsl_backend.DISTRO == "PS5EowBuilder-v3"
    assert wsl_backend.USER == "eow"
    assert wsl_backend.MARKER == "eow-builder-image-v3"
    assert wsl_backend.MARKER_PATH == "/etc/eow-builder-image"
    assert wsl_supervisor.MAGIC == "eow-build-session-v1"


def test_wsl_entry_requires_ninja_and_gcc() -> None:
    assert "ninja" in wsl_entry.REQUIRED_WSL_TOOLS
    assert "gcc" in wsl_entry.REQUIRED_WSL_TOOLS
    assert "g++" in wsl_entry.REQUIRED_WSL_TOOLS
    assert "dotnet" in wsl_entry.REQUIRED_WSL_TOOLS
    assert "spirv-val" in wsl_entry.REQUIRED_WSL_TOOLS
    # PS5RecompHub-v2 provides gcc/g++ for host tools and ps5-kit clang for PS5 cross-compile.
    assert "clang" not in wsl_entry.REQUIRED_WSL_TOOLS


def test_headless_port_config_and_eboot_only_contract() -> None:
    import json
    from scripts import build_port_ps5

    cfg = json.loads((Path(__file__).resolve().parents[1] / "port_config.json").read_text(encoding="utf-8"))
    assert cfg["has_gui"] is False
    assert cfg["headless"] is True
    assert cfg["supports_framegen"] is False
    assert cfg["supports_fps_hud"] is True
    args = build_port_ps5.parse_args(["--game-dir", "/tmp/g", "--eboot-only"])
    assert args.eboot_only is True


def test_wsl_factory_setup_includes_eow_lifter_and_build_deps() -> None:
    setup = prepare_private_wsl_image.build_factory_setup("eow")
    for token in (
        "ninja-build",
        "clang",
        "libopus-dev",
        "/usr/include/opus/opus.h",
        "/usr/include/vma/vk_mem_alloc.h",
        "unicorn",
        "capstone",
        "zstandard",
        "eow-builder-image-v3",
    ):
        assert token in setup, f"Missing {token!r} in WSL factory setup"


def test_gui_routes_windows_builds_through_wsl_backend() -> None:
    gui_src = (Path(__file__).resolve().parents[1] / "builder" / "gui.py").read_text(encoding="utf-8")
    assert "from builder import wsl_backend" in gui_src
    assert 'if os.name == "nt" and wsl_backend is not None:' in gui_src
    assert "wsl_backend.run_wsl_build(" in gui_src
    assert "wsl_backend.generate_artwork(" in gui_src
    assert "wsl_backend.collect_readiness(" in gui_src
