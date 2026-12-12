"""Regression tests for Windows WSL2 backend routing (fixes GitHub issue #1)."""
from __future__ import annotations

from pathlib import Path

from builder import wsl_backend, wsl_entry, wsl_supervisor
from scripts import prepare_private_wsl_image


def test_wsl_backend_constants_for_eow() -> None:
    assert wsl_backend.DISTRO == "PS5EowBuilder-v2"
    assert wsl_backend.USER == "eow"
    assert wsl_backend.MARKER == "eow-builder-image-v2"
    assert wsl_backend.MARKER_PATH == "/etc/eow-builder-image"
    assert wsl_supervisor.MAGIC == "eow-build-session-v1"


def test_wsl_entry_requires_ninja_and_clang() -> None:
    assert "ninja" in wsl_entry.REQUIRED_WSL_TOOLS
    assert "clang" in wsl_entry.REQUIRED_WSL_TOOLS
    assert "dotnet" in wsl_entry.REQUIRED_WSL_TOOLS
    assert "spirv-val" in wsl_entry.REQUIRED_WSL_TOOLS


def test_wsl_factory_setup_includes_eow_lifter_and_build_deps() -> None:
    setup = prepare_private_wsl_image.build_factory_setup("eow")
    for token in ("ninja-build", "clang", "unicorn", "capstone", "zstandard", "eow-builder-image-v2"):
        assert token in setup, f"Missing {token!r} in WSL factory setup"


def test_gui_routes_windows_builds_through_wsl_backend() -> None:
    gui_src = (Path(__file__).resolve().parents[1] / "builder" / "gui.py").read_text(encoding="utf-8")
    assert "from builder import wsl_backend" in gui_src
    assert 'if os.name == "nt" and wsl_backend is not None:' in gui_src
    assert "wsl_backend.run_wsl_build(" in gui_src
    assert "wsl_backend.generate_artwork(" in gui_src
    assert "wsl_backend.collect_readiness(" in gui_src
