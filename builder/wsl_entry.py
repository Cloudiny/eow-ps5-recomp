# eow-ps5-recomp — Linux WSL2 worker entry point for Windows Builder.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Linux worker for the Windows GUI. Requests arrive as JSON over stdin."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Any

from builder import (
    APP_NAME,
    DEFAULT_FPS_CAP,
    DEFAULT_RES,
    ENV_PREFIX,
    PORT_SLUG,
    PROJECT_ROOT,
    cli,
    ffpkg,
    game_source,
)
from builder.artwork import ArtworkOptions, generate_port_artwork
from builder.bc7_dds import _ensure_native_encoder, generate_ps5_home_dds
from builder.bundled_sdk import installed_sdk
from builder.wsl_backend import MARKER, MARKER_PATH, PROGRESS, RESULT
from scripts.setup_ps5_sdk import verify_ps5_sdk

IMAGE_MARKER_PATH = Path(MARKER_PATH)
_WSL_UNC_RE = re.compile(r"^[\\/]{2}(wsl\$|wsl\.localhost)[\\/]([^\\/]+)(.*)$", re.IGNORECASE)

_PATH_KEYS: tuple[str, ...] = (
    "sdk_dir",
    "game_dir",
    "game_input",
    "title_dir",
    "shader_cache_dir",
    "shaders_dir",
    "prompts_dir",
    "keys_path",
    "out_ffpkg",
    "ffpkg_out",
    "cover_image",
    "logo_image",
)

REQUIRED_WSL_TOOLS: tuple[str, ...] = (
    "gcc",
    "g++",
    "ninja",
    "zstd",
    "tar",
    "dotnet",
    "spirv-val",
)


def _emit_progress(pct: int, message: str) -> None:
    print(PROGRESS + json.dumps([pct, message]), flush=True)


def convert(direction: str, path: str | Path) -> str:
    """Convert between Windows and Linux paths inside WSL2; reject foreign WSL distros."""
    raw = str(path)
    if direction == "-u":
        match = _WSL_UNC_RE.match(raw)
        if match:
            target_distro = match.group(2)
            active_distro = os.environ.get("WSL_DISTRO_NAME", "")
            if target_distro.casefold() != active_distro.casefold():
                raise ValueError(
                    f"Select the SDK and files from the active WSL distribution: {raw}"
                )
            rel_parts = [part for part in match.group(3).replace("\\", "/").split("/") if part]
            return str(PurePosixPath("/", *rel_parts))
    return subprocess.check_output(
        ["wslpath", direction, raw],
        encoding="utf-8",
        shell=False,
    ).rstrip("\r\n")


def _run_artwork(options: dict[str, Any]) -> str:
    title_dir = Path(options["title_dir"])
    sce_sys = title_dir / "sce_sys"
    cover = Path(options["cover_image"]) if options.get("cover_image") is not None else None
    logo = Path(options["logo_image"]) if options.get("logo_image") is not None else None
    if cover is not None and not cover.is_file():
        raise FileNotFoundError(f"Cover image not found: {cover}")
    if logo is not None and not logo.is_file():
        raise FileNotFoundError(f"Logo image not found: {logo}")

    _emit_progress(10, "[art] Preparing native BC7 encoder...")
    if _ensure_native_encoder() is None:
        raise RuntimeError(
            "Private Linux BC7 encoder unavailable; check the bundled GCC and cache permissions."
        )

    opts = ArtworkOptions(
        cover_image=cover,
        logo_image=logo,
        fit_mode=str(options.get("fit_mode", "cover")),
        cover_zoom=float(options.get("cover_zoom", 1.0)),
        cover_offset_x=float(options.get("cover_offset_x", 0.0)),
        cover_offset_y=float(options.get("cover_offset_y", 0.0)),
        logo_scale=float(options.get("logo_scale", 0.86)),
        logo_offset_x=float(options.get("logo_offset_x", 0.0)),
        logo_offset_y=float(options.get("logo_offset_y", 0.30)),
    )
    sce_sys.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".artwork-", dir=sce_sys) as folder:
        staging = Path(folder)
        _emit_progress(20, "[art] Composing game icon and cover...")
        generate_port_artwork(staging, options=opts)
        _emit_progress(45, "[art] Encoding two 4K BC7 DDS backgrounds...")
        generate_ps5_home_dds(staging, options=opts)
        _emit_progress(90, "[art] Publishing generated artwork...")
        names = ("icon0.png", "pic0.dds", "pic1.dds")
        for name in names:
            if not (staging / name).is_file() or not (staging / name).stat().st_size:
                raise RuntimeError(f"Missing generated artwork: {name}")
        for name in names:
            (staging / name).replace(sce_sys / name)
        for stale in ("pic0.png", "pic1.png"):
            (sce_sys / stale).unlink(missing_ok=True)
    return convert("-w", sce_sys)


def _artwork_options_from_dict(options: dict[str, Any]) -> ArtworkOptions | None:
    if options.get("cover_image") is None and options.get("logo_image") is None:
        return None
    return ArtworkOptions(
        cover_image=options.get("cover_image"),
        logo_image=options.get("logo_image"),
        fit_mode=str(options.get("fit_mode", "cover")),
        cover_zoom=float(options.get("cover_zoom", 1.0)),
        cover_offset_x=float(options.get("cover_offset_x", 0.0)),
        cover_offset_y=float(options.get("cover_offset_y", 0.0)),
        logo_scale=float(options.get("logo_scale", 0.86)),
        logo_offset_x=float(options.get("logo_offset_x", 0.0)),
        logo_offset_y=float(options.get("logo_offset_y", 0.30)),
    )


def _resolve_prompts_dir(title_dir: Path, layout: str) -> Path:
    local_prompts = title_dir / cli.prompts_dir_name_for_layout(layout)
    if local_prompts.is_dir():
        return local_prompts
    if (title_dir / "romfs-patches-ps").is_dir():
        return title_dir / "romfs-patches-ps"
    return cli.default_prompts_dir(layout)


def _resolve_romfs_index(title_dir: Path) -> Path | None:
    for candidate in (
        title_dir / "romfs-index.bin",
        title_dir / ".work" / "build" / PORT_SLUG / "romfs-index.bin",
        PROJECT_ROOT / "build" / PORT_SLUG / "romfs-index.bin",
    ):
        if candidate.is_file():
            return candidate
    return None


def dispatch(action: str, options: dict[str, Any]) -> Any:
    """Validate WSL2 environment, convert host paths, and execute the requested builder action."""
    if action not in ("check", "build", "ffpkg", "artwork"):
        raise ValueError(f"Unknown WSL operation: {action}")
    if "wsl2" not in platform.release().lower() or platform.machine() != "x86_64":
        raise RuntimeError("Select an x86-64 WSL2 distribution for the Linux PS5 SDK.")

    for key in _PATH_KEYS:
        if options.get(key) is not None:
            options[key] = Path(convert("-u", options[key]))

    if not IMAGE_MARKER_PATH.is_file() or IMAGE_MARKER_PATH.read_text(encoding="ascii").strip() != MARKER:
        raise RuntimeError(f"Unexpected Linux environment; use the private {APP_NAME} image.")

    if action == "artwork":
        return _run_artwork(options)

    missing = [tool for tool in REQUIRED_WSL_TOOLS if not shutil.which(tool)]
    if missing:
        raise RuntimeError("Offline Linux image is missing: " + ", ".join(missing))

    runtimes = subprocess.check_output(["dotnet", "--list-runtimes"], text=True, shell=False)
    if "Microsoft.NETCore.App" not in runtimes:
        raise RuntimeError("Offline Linux image is missing .NET runtime.")

    universal_sdk = os.environ.get("PS5_UNIVERSAL_SDK_DIR", "").strip()
    sdk = options.get("sdk_dir") or (Path(universal_sdk) if universal_sdk else None) or installed_sdk()
    if sdk is None:
        raise RuntimeError("Bundled PS5 SDK is missing. Extract the entire release ZIP.")
    options["sdk_dir"] = sdk
    verify_ps5_sdk(sdk)
    os.environ[f"{ENV_PREFIX}_PS5_SDK_SRC"] = str(sdk)
    os.environ["PS5_SDK_SRC"] = str(sdk)

    # Ensure bundled pydeps (unicorn/capstone) are visible to gen.py inside PS5RecompHub-v2.
    extra_py = [str(p) for p in (PROJECT_ROOT / "pydeps", PROJECT_ROOT / "_pydeps") if p.is_dir()]
    if extra_py:
        for p in extra_py:
            if p not in sys.path:
                sys.path.insert(0, p)
        cur_py = os.environ.get("PYTHONPATH", "")
        os.environ["PYTHONPATH"] = os.pathsep.join(extra_py + ([cur_py] if cur_py else []))

    if action == "check":
        return cli.collect_readiness()

    os.environ["PYTHONUNBUFFERED"] = "1"
    title_dir: Path = options["title_dir"]
    # Keep heavy intermediate C/object caches on fast WSL2 ext4 when title_dir is on /mnt/<drive>/ (9p NTFS).
    if str(title_dir).startswith("/mnt/") and not os.environ.get(f"{ENV_PREFIX}_WORK_ROOT"):
        ext4_work = Path.home() / ".cache" / f"{PORT_SLUG}-ps5-work"
        ext4_work.mkdir(parents=True, exist_ok=True)
        os.environ[f"{ENV_PREFIX}_WORK_ROOT"] = str(ext4_work)
        os.environ["PORT_WORK_ROOT"] = str(ext4_work)
    raw_game = options.get("game_dir") or options.get("game_input")
    shaders_dir: Path | None = options.get("shaders_dir") or options.get("shader_cache_dir")
    prompts_dir: Path | None = options.get("prompts_dir")
    prompts_layout = str(options.get("prompts_layout", "western"))
    storage_root = str(options.get("storage_root", "/mnt/ext1"))
    include_shaders = bool(options.get("include_shaders", True))
    include_prompts = bool(options.get("include_prompts", True))
    eboot_only = bool(options.get("eboot_only", False))
    out_ffpkg = options.get("out_ffpkg") or options.get("ffpkg_out")

    def _log_build(line: str) -> None:
        _emit_progress(15, line)

    def _log_ffpkg(line: str) -> None:
        _emit_progress(88, line)

    resolved_game: Path
    if raw_game is not None:
        _emit_progress(5, "[1/7] Resolving game dump...")
        resolved_game = game_source.resolve_game_source(
            raw_game,
            work_dir=title_dir.parent / "extracted-dumps",
            upstream_root=cli.resolve_upstream_root(),
            keys_path=options.get("keys_path"),
            log_cb=_log_build,
        )
    elif action == "ffpkg" and (title_dir / "game" / "exefs").is_dir():
        resolved_game = title_dir / "game"
    else:
        raise ValueError("game_dir / game_input is required")

    if action == "ffpkg":
        _emit_progress(88, "[ffpkg] Packing All-in-One UFS2 .ffpkg...")
        resolved_prompts = prompts_dir or _resolve_prompts_dir(title_dir, prompts_layout)
        resolved_shaders = (
            (shaders_dir or (title_dir / "shader-cache"))
            if include_shaders
            else None
        )
        pkg_path = ffpkg.build_ffpkg(
            title_dir,
            game_dir=resolved_game,
            romfs_index=_resolve_romfs_index(title_dir),
            shader_cache_dir=resolved_shaders if (resolved_shaders and resolved_shaders.is_dir()) else None,
            prompts_dir=resolved_prompts if (include_prompts and resolved_prompts.is_dir()) else None,
            out_ffpkg=out_ffpkg,
            progress_cb=_log_ffpkg,
        )
        return convert("-w", pkg_path)

    _emit_progress(15, f"[2/7] Running {APP_NAME} PS5 build pipeline{' (Fast Update eboot_only)' if eboot_only else ''}...")
    eboot = cli.run_build_pipeline(
        game_dir=resolved_game,
        title_dir=title_dir,
        res=str(options.get("res", DEFAULT_RES)),
        hz=int(options.get("hz", DEFAULT_FPS_CAP)),
        frame_gen=str(options.get("frame_gen", "off")),
        storage_root=storage_root,
        include_prompts=include_prompts and not eboot_only,
        prompts_layout=prompts_layout,
        prompts_dir=prompts_dir,
        include_shaders=include_shaders and not eboot_only,
        shaders_dir=shaders_dir,
        jobs=options.get("jobs"),
        artwork_options=_artwork_options_from_dict(options),
        keys_path=options.get("keys_path"),
        eboot_only=eboot_only,
        log_cb=_log_build,
    )

    if options.get("pack_ffpkg") and not eboot_only:
        _emit_progress(84, "[ffpkg] Packing All-in-One UFS2 .ffpkg...")
        resolved_prompts = prompts_dir or _resolve_prompts_dir(title_dir, prompts_layout)
        resolved_shaders: Path | None = None
        if include_shaders:
            if shaders_dir is not None and shaders_dir.is_dir():
                resolved_shaders = shaders_dir
            elif (title_dir / "shader-cache" / "shader-cache.pack").is_file():
                resolved_shaders = title_dir / "shader-cache"
            else:
                resolved_shaders = cli.default_shaders_dir()
        pkg_path = ffpkg.build_ffpkg(
            title_dir,
            game_dir=resolved_game,
            romfs_index=_resolve_romfs_index(title_dir),
            shader_cache_dir=resolved_shaders if (resolved_shaders and resolved_shaders.is_dir()) else None,
            prompts_dir=resolved_prompts if (include_prompts and resolved_prompts.is_dir()) else None,
            out_ffpkg=out_ffpkg,
            progress_cb=_log_ffpkg,
        )
        return convert("-w", pkg_path)

    return convert("-w", eboot)


if __name__ == "__main__":
    try:
        result = dispatch(sys.argv[1], json.loads(sys.stdin.readline()))
        print(RESULT + json.dumps(result), flush=True)
    except Exception as exc:
        sys.exit(str(exc))
