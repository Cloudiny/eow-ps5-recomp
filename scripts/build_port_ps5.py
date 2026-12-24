#!/usr/bin/env python3
# ps5-switch-recomp-template — Parameterized Switch-to-PS5 static recompilation build pipeline.
# SPDX-License-Identifier: GPL-3.0-or-later
"""End-to-end PS5 build pipeline parameterized by port_config.json (Zero external script dependencies)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from builder import (  # noqa: E402
    APP_NAME,
    APP_TITLE,
    DATA_SLUG,
    ENV_PREFIX,
    FLEXIBLE_MEMORY_BYTES,
    INI_NAME,
    PORT_SLUG,
    TITLE_ID,
    UPSTREAM_REPO_NAME,
    env_get,
)
from builder import romfs_index  # noqa: E402
from builder.ftp_deploy import SUPPORTED_STORAGE_ROOTS, normalize_storage_root  # noqa: E402

SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_runtime_ps5  # noqa: E402
import build_smoke_ps5  # noqa: E402
import gen_ps5_ini  # noqa: E402


def _resolve_upstream_root() -> Path:
    env_up = env_get("UPSTREAM_SRC")
    if env_up:
        return Path(env_up).expanduser().resolve()
    vendored = PROJECT_ROOT / "third_party" / "upstream"
    if (vendored / "runtime").is_dir():
        return vendored
    return PROJECT_ROOT.parent / UPSTREAM_REPO_NAME


def _resolve_sdk_dir() -> Path:
    env_sdk = env_get("PS5_SDK_SRC")
    if env_sdk:
        return Path(env_sdk).expanduser().resolve()
    return PROJECT_ROOT / "third_party" / "ps5-sdk"


UPSTREAM_ROOT = _resolve_upstream_root()
UPSTREAM_RECOMP = UPSTREAM_ROOT / "recomp"
UPSTREAM_TOOLS = UPSTREAM_ROOT / "tools"
UPSTREAM_RUNTIME = UPSTREAM_ROOT / "runtime"
PS5_DIR = PROJECT_ROOT / "ps5"
PS5_INCLUDE_DIR = PS5_DIR / "include"
SDK_DIR = _resolve_sdk_dir()
KIT_DIR = SDK_DIR / "kit"
TOOLS_DIR = SDK_DIR / "tools" / "bin"

DEFAULT_MODULES = ("main", "sdk")
GEN_WARN_FLAGS = (
    "-fno-strict-aliasing",
    "-Wno-return-type",
    "-Wno-unused-label",
    "-fvisibility=hidden",
)


def _upstream_python_env(extra_paths: list[Path] | None = None) -> dict[str, str]:
    """Build subprocess env clearing AppImage PYTHONSAFEPATH=1 for upstream scripts."""
    env = os.environ.copy()
    env.pop("PYTHONSAFEPATH", None)
    entries = [str(p) for p in (extra_paths or ()) if str(p)]
    if existing := env.get("PYTHONPATH", ""):
        entries.append(existing)
    if entries:
        env["PYTHONPATH"] = os.pathsep.join(entries)
    return env


def ps5_paths_for_storage(storage_root: str = "/data") -> dict[str, str]:
    norm = normalize_storage_root(storage_root)
    data_root = f"{norm}/{DATA_SLUG}"
    return {
        "exefs": f"{data_root}/game/exefs",
        "romfs": f"{data_root}/game/romfs",
        "profile": f"{data_root}/saves",
    }


def _writable_work_root(out_dir: Path | None = None) -> Path:
    """Return writable build root honoring WORK_ROOT / custom --out-dir/.work (zero $HOME writes)."""
    env_work = env_get("WORK_ROOT")
    if env_work:
        return Path(env_work).expanduser().resolve()
    if out_dir is not None:
        resolved_out = out_dir.expanduser().resolve()
        if str(resolved_out.parent) != "/":
            return resolved_out / ".work"
    if env_get("APPIMAGE_ROOT"):
        cwd = Path.cwd()
        if not str(cwd).startswith("/tmp/.mount_") and os.access(cwd, os.W_OK):
            root = cwd.parent if cwd.name == "out" and os.access(cwd.parent, os.W_OK) else cwd
            return root / ".work"
        return Path(f"/tmp/{APP_NAME}-work")
    return PROJECT_ROOT


def available_ram_bytes() -> int:
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        return 8 * (1024**3)


def default_jobs(budget_mib: int = 768, reserve_mib: int = 1024) -> int:
    nproc = os.cpu_count() or 4
    avail_mib = available_ram_bytes() // (1024 * 1024)
    usable_mib = max(budget_mib, avail_mib - reserve_mib)
    return min(nproc, max(1, usable_mib // max(1, budget_mib)))


def write_if_changed(path: Path, text: str) -> bool:
    if path.is_file() and path.read_text(encoding="utf-8", errors="replace") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return True


def write_bytes_if_changed(path: Path, data: bytes) -> bool:
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def write_rsp(path: Path, args: list[str]) -> str:
    lines = [f'"{arg.replace(chr(92), "/").replace(chr(34), chr(92) + chr(34))}"\n' for arg in args]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines), encoding="utf-8")
    return f"@{path}"


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def c_string(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def ninja_path(p: Path) -> str:
    return p.as_posix().replace("$", "$$").replace(" ", "$ ").replace(":", "$:")


def cmd_arg(s: str) -> str:
    return shlex.quote(s).replace("$", "$$")


def port_version() -> str:
    ver_file = PROJECT_ROOT / "VERSION"
    ver = ver_file.read_text(encoding="utf-8").strip() if ver_file.is_file() else "0.2.0-ps5"
    if "+" not in ver and (PROJECT_ROOT / ".git").exists():
        res = subprocess.run(
            ["git", "-C", str(PROJECT_ROOT), "rev-parse", "--short=7", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.stdout.strip():
            ver = f"{ver}+{res.stdout.strip()}"
    return ver


def discover_game_paths(game_dir: Path) -> tuple[Path, Path | None, Path | None, list[Path]]:
    """Discover (exefs_dir, base_romfs, update_romfs, dlc_romfs_dirs) in any standard layout."""
    updates_root = game_dir / "updates"
    update_dirs: list[tuple[int, Path]] = []
    if updates_root.is_dir():
        for child in updates_root.iterdir():
            if child.is_dir():
                ver = int(child.name) if child.name.isdigit() else 0
                update_dirs.append((ver, child))
        update_dirs.sort(key=lambda pair: pair[0], reverse=True)

    exefs_dir: Path | None = None
    upd_romfs: Path | None = None
    for _, cand in update_dirs:
        if exefs_dir is None and (cand / "exefs" / "main").is_file():
            exefs_dir = cand / "exefs"
        if upd_romfs is None and (cand / "romfs").is_dir():
            upd_romfs = cand / "romfs"

    if exefs_dir is None:
        for cand in (game_dir / "base" / "exefs", game_dir / "exefs"):
            if (cand / "main").is_file():
                exefs_dir = cand
                break
    if exefs_dir is None:
        raise SystemExit(f"Missing ExeFS ('main', 'sdk', 'rtld', 'main.npdm') under {game_dir}")

    base_romfs: Path | None = None
    for cand in (game_dir / "base" / "romfs", game_dir / "romfs"):
        if cand.is_dir():
            base_romfs = cand
            break

    dlc_dirs: list[Path] = []
    dlc_root = game_dir / "dlc"
    if dlc_root.is_dir():
        for child in sorted(dlc_root.iterdir()):
            if not child.is_dir():
                continue
            for sub in (child / "0" / "romfs", child / "romfs"):
                if sub.is_dir():
                    dlc_dirs.append(sub)
                    break

    return exefs_dir, base_romfs, upd_romfs, dlc_dirs


def validate_exefs(exefs_dir: Path, expected_path: Path | None = None) -> tuple[dict, dict[str, str]]:
    required = ("main", "sdk", "rtld", "main.npdm")
    for name in required:
        if not (exefs_dir / name).is_file():
            raise SystemExit(f"Missing required ExeFS file: {exefs_dir / name}")

    expected_data: dict = {}
    if expected_path is not None and expected_path.is_file():
        expected_data = json.loads(expected_path.read_text(encoding="utf-8"))
        want_hashes: dict[str, str] = expected_data.get("exefs_sha256", {})
        actual_hashes: dict[str, str] = {}
        for name in sorted(want_hashes):
            p = exefs_dir / name
            if not p.is_file():
                raise SystemExit(f"Missing expected ExeFS file {p}")
            digest = file_sha256(p)
            if digest.lower() != want_hashes[name].lower():
                raise SystemExit(
                    f"ExeFS SHA-256 mismatch for {p}: got {digest}, expected {want_hashes[name]}"
                )
            actual_hashes[name] = digest
        return expected_data, actual_hashes

    return expected_data, {name: file_sha256(exefs_dir / name) for name in required}


def read_layout(gen_dir: Path) -> list[tuple[str, int, int]]:
    data = json.loads((gen_dir / "layout.json").read_text(encoding="utf-8"))
    return [(m["name"], int(m["base"], 16), int(m["size"], 16)) for m in data]


def chunk_files(gen_dir: Path, mod: str) -> list[Path]:
    mod_dir = gen_dir / mod
    data = json.loads((mod_dir / "manifest.json").read_text(encoding="utf-8"))
    entries = data if isinstance(data, list) else data.get("chunks", data.get("files"))
    if entries is None:
        raise SystemExit(f'{mod_dir / "manifest.json"}: missing "chunks" or "files" list')
    names = [
        Path(entry if isinstance(entry, str) else entry.get("file", entry.get("path", entry.get("name")))).name
        for entry in entries
    ]
    table = f"{mod}_table.c"
    if table not in names:
        names.append(table)
    files = [mod_dir / n for n in names]
    missing = [str(f) for f in files if not f.is_file()]
    if missing:
        raise SystemExit(f"{mod}: {len(missing)} lifted C files missing (first: {missing[0]})")
    return files


def lifted_outputs_exist(gen_dir: Path, modules: tuple[str, ...]) -> bool:
    if not (gen_dir / "layout.json").is_file() or not (gen_dir / "layout.h").is_file():
        return False
    for mod in modules:
        if not (gen_dir / mod / "manifest.json").is_file():
            return False
        try:
            if not chunk_files(gen_dir, mod):
                return False
        except SystemExit:
            return False
    return True


def run_lift(
    exefs_dir: Path,
    gen_dir: Path,
    modules: tuple[str, ...],
    jobs: int,
    *,
    patches_txt: Path | None = None,
    force: bool = False,
) -> None:
    if not force and lifted_outputs_exist(gen_dir, modules):
        print(f"[lift] Reusing existing lifted C in {gen_dir}")
        return

    gen_py = UPSTREAM_RECOMP / "gen.py"
    if not gen_py.is_file():
        raise FileNotFoundError(
            f"Missing upstream generator: {gen_py}. "
            f"Clone {UPSTREAM_REPO_NAME} or set {ENV_PREFIX}_UPSTREAM_SRC."
        )

    gen_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(gen_py),
        "--exefs",
        str(exefs_dir),
        "--out",
        str(gen_dir),
        "--modules",
        ",".join(modules),
        "--jobs",
        str(jobs),
    ]
    if patches_txt is not None and patches_txt.is_file():
        cmd.extend(["--patches", str(patches_txt)])

    print(f"[lift] Running gen.py ({','.join(modules)}, jobs={jobs}) -> {gen_dir}")
    res = subprocess.run(
        cmd,
        cwd=UPSTREAM_ROOT,
        env=_upstream_python_env([UPSTREAM_RECOMP, UPSTREAM_TOOLS]),
        check=False,
    )
    if res.returncode != 0:
        raise SystemExit(f"recomp/gen.py failed (rc={res.returncode})")


def _scan_loose_tree_paths(root: Path) -> dict[str, tuple[Path, int]]:
    files: dict[str, tuple[Path, int]] = {}
    root_str = str(root)
    stack: list[str] = [root_str]
    while stack:
        cur = stack.pop()
        with os.scandir(cur) as it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    rel = os.path.relpath(entry.path, root_str).replace(os.sep, "/")
                    files[rel] = (Path(entry.path), entry.stat(follow_symlinks=False).st_size)
    return files


def _pack_tree_to_romfs_bin(
    file_paths: dict[str, tuple[Path, int]],
    out_image: Path,
    index_json_path: Path | None = None,
) -> tuple[int, str, list[dict[str, object]]]:
    ordered = sorted(file_paths.items(), key=lambda item: item[0].encode("utf-8"))
    entries: list[dict[str, object]] = []
    off = 0
    for rel, (_, size) in ordered:
        off += -off % 16
        entries.append({"path": rel, "offset": off, "size": size})
        off += size
    expected_size = off

    if out_image.is_file() and out_image.stat().st_size == expected_size:
        if index_json_path is not None and index_json_path.is_file():
            try:
                existing = json.loads(index_json_path.read_text(encoding="utf-8"))
                if (
                    existing.get("status") == "pass"
                    and existing.get("romfs_size") == expected_size
                    and len(existing.get("files", [])) == len(entries)
                    and isinstance(existing.get("romfs_sha256"), str)
                    and len(existing["romfs_sha256"]) == 64
                ):
                    print(
                        f"[romfs] Reusing existing packed {out_image} "
                        f"({len(entries):,} files, {expected_size / (1024**3):.2f} GiB)"
                    )
                    return expected_size, existing["romfs_sha256"], entries
            except (OSError, ValueError):
                pass
        elif index_json_path is None:
            return expected_size, "", entries

    out_image.parent.mkdir(parents=True, exist_ok=True)
    tmp_image = out_image.with_name(out_image.name + ".tmp")
    sha = hashlib.sha256()
    t0 = time.monotonic()
    chunk_size = 8 << 20
    cur_off = 0
    print(
        f"[romfs] Packing {len(ordered):,} merged files ({expected_size / (1024**3):.2f} GiB) -> {out_image} ...",
        flush=True,
    )
    try:
        with open(tmp_image, "wb") as dst:
            for idx, (_, (src_path, size)) in enumerate(ordered):
                pad = -cur_off % 16
                if pad:
                    zpad = b"\x00" * pad
                    dst.write(zpad)
                    sha.update(zpad)
                    cur_off += pad
                written = 0
                with open(src_path, "rb") as src:
                    while chunk := src.read(chunk_size):
                        dst.write(chunk)
                        sha.update(chunk)
                        written += len(chunk)
                if written != size:
                    raise OSError(
                        f"File size changed while packing {src_path}: expected {size}, wrote {written}"
                    )
                cur_off += written
                if idx and idx % 20000 == 0:
                    print(
                        f"[romfs]   {idx:,}/{len(ordered):,} files ({cur_off / (1024**3):.2f} GiB)...",
                        flush=True,
                    )
        os.replace(tmp_image, out_image)
    except Exception:
        tmp_image.unlink(missing_ok=True)
        raise

    digest = sha.hexdigest()
    if index_json_path is not None:
        index_json_path.parent.mkdir(parents=True, exist_ok=True)
        manifest = {
            "status": "pass",
            "source": "packed merged base+update RomFS by scripts/build_port_ps5.py",
            "romfs_size": expected_size,
            "romfs_sha256": digest,
            "files": entries,
        }
        index_json_path.write_text(json.dumps(manifest), encoding="utf-8")

    print(
        f"[romfs] Packed {len(entries):,} files ({expected_size / (1024**3):.2f} GiB, "
        f"sha256={digest[:16]}...) in {time.monotonic() - t0:.1f}s -> {out_image}",
        flush=True,
    )
    return expected_size, digest, entries


def _build_loose_index_from_map(file_map: dict[str, int]) -> tuple[bytes, int, str, int]:
    entries: list[dict[str, object]] = []
    off = 0
    inv_hash = hashlib.sha256()
    for rel in sorted(file_map, key=lambda p: p.encode("utf-8")):
        size = file_map[rel]
        off += -off % 16
        entries.append({"path": rel, "offset": off, "size": size})
        inv_hash.update(f"{rel}\0{off}:{size}\n".encode("utf-8"))
        off += size
    manifest = {
        "status": "pass",
        "romfs_size": off,
        "romfs_sha256": inv_hash.hexdigest(),
        "files": entries,
    }
    return romfs_index.build_index(manifest), off, inv_hash.hexdigest(), len(entries)


def build_merged_romfs_index(game_dir: Path, build_dir: Path) -> dict[str, Any]:
    _, base_romfs, upd_romfs, dlc_dirs = discover_game_paths(game_dir)
    if base_romfs is None and upd_romfs is None:
        raise SystemExit(f"Missing RomFS directories under {game_dir}")

    t0 = time.monotonic()
    merged: dict[str, int] = {}
    base_count = 0
    upd_count = 0
    if base_romfs is not None:
        base_map = {k: v[1] for k, v in _scan_loose_tree_paths(base_romfs).items()}
        base_count = len(base_map)
        merged.update(base_map)
    if upd_romfs is not None:
        upd_map = {k: v[1] for k, v in _scan_loose_tree_paths(upd_romfs).items()}
        upd_count = len(upd_map)
        merged.update(upd_map)

    idx_bytes, virtual_size, inv_sha, file_count = _build_loose_index_from_map(merged)
    idx_sha = hashlib.sha256(idx_bytes).hexdigest()

    build_dir.mkdir(parents=True, exist_ok=True)
    write_bytes_if_changed(build_dir / "romfs-index.bin", idx_bytes)
    cfg_text = (
        "// RomFS image and index identity, generated by scripts/build_port_ps5.py; do not edit.\n"
        "#pragma once\n"
        f"#define ROMFS_IMAGE_SIZE {virtual_size}ull\n"
        f'#define ROMFS_IMAGE_SHA256 "{inv_sha}"\n'
        f'#define ROMFS_INDEX_SHA256 "{idx_sha}"\n'
        f"#define ROMFS_FILE_COUNT {file_count}ull\n"
    )
    write_if_changed(build_dir / "romfs_config.h", cfg_text)

    dlc_count = 0
    if dlc_dirs:
        dlc_merged: dict[str, int] = {}
        for d in dlc_dirs:
            dlc_merged.update({k: v[1] for k, v in _scan_loose_tree_paths(d).items()})
        aoc_bytes, _, _, dlc_count = _build_loose_index_from_map(dlc_merged)
        write_bytes_if_changed(build_dir / "aoc-0" / "aoc-index.bin", aoc_bytes)

    meta = {
        "game_dir": str(game_dir.resolve()),
        "base_file_count": base_count,
        "update_file_count": upd_count,
        "merged_file_count": file_count,
        "virtual_romfs_size": virtual_size,
        "romfs_index_bytes": len(idx_bytes),
        "romfs_index_sha256": idx_sha,
        "romfs_image_sha256": inv_sha,
        "dlc_file_count": dlc_count,
        "elapsed_s": round(time.monotonic() - t0, 2),
    }
    write_if_changed(build_dir / "romfs_meta.json", json.dumps(meta, indent=2) + "\n")
    print(
        f"[romfs] Merged {file_count} entries (base={base_count}, update={upd_count}, "
        f"dlc={dlc_count}), index={len(idx_bytes):,} B in {meta['elapsed_s']:.1f}s"
    )
    return meta


def stage_packed_game_files(
    game_dir: Path,
    out_dir: Path,
    build_dir: Path,
    *,
    include_dlc: bool = False,
) -> dict[str, Any]:
    exefs_src, base_romfs, upd_romfs, dlc_dirs = discover_game_paths(game_dir)
    exefs_dst = out_dir / "game" / "exefs"
    exefs_dst.mkdir(parents=True, exist_ok=True)
    staged_exefs: list[str] = []
    for name in ("main", "sdk", "rtld", "main.npdm"):
        src = exefs_src / name
        if src.is_file():
            dst = exefs_dst / name
            if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
                shutil.copy2(src, dst)
            staged_exefs.append(name)

    merged: dict[str, tuple[Path, int]] = {}
    if base_romfs is not None:
        merged.update(_scan_loose_tree_paths(base_romfs))
    if upd_romfs is not None:
        merged.update(_scan_loose_tree_paths(upd_romfs))
    if not merged:
        raise SystemExit(f"Missing RomFS files to pack under {game_dir}")

    romfs_out_dir = out_dir / "game" / "romfs"
    romfs_bin = romfs_out_dir / "romfs.bin"
    packed_size, packed_sha, entries = _pack_tree_to_romfs_bin(
        merged,
        romfs_bin,
        index_json_path=romfs_out_dir / "index.json",
    )

    idx_bytes = romfs_index.build_index(
        {"status": "pass", "romfs_size": packed_size, "romfs_sha256": packed_sha, "files": entries}
    )
    idx_sha = hashlib.sha256(idx_bytes).hexdigest()
    build_dir.mkdir(parents=True, exist_ok=True)
    write_bytes_if_changed(build_dir / "romfs-index.bin", idx_bytes)
    cfg_text = (
        "// RomFS image and index identity, generated by scripts/build_port_ps5.py; do not edit.\n"
        "#pragma once\n"
        f"#define ROMFS_IMAGE_SIZE {packed_size}ull\n"
        f'#define ROMFS_IMAGE_SHA256 "{packed_sha}"\n'
        f'#define ROMFS_INDEX_SHA256 "{idx_sha}"\n'
        f"#define ROMFS_FILE_COUNT {len(entries)}ull\n"
    )
    write_if_changed(build_dir / "romfs_config.h", cfg_text)

    dlc_packed_bin: Path | None = None
    if include_dlc and dlc_dirs:
        dlc_paths: dict[str, tuple[Path, int]] = {}
        for d in dlc_dirs:
            dlc_paths.update(_scan_loose_tree_paths(d))
        if dlc_paths:
            dlc_packed_bin = out_dir / "aoc-0" / "romfs.bin"
            _pack_tree_to_romfs_bin(dlc_paths, dlc_packed_bin, index_json_path=None)

    return {
        "exefs_files": staged_exefs,
        "romfs_bin": str(romfs_bin),
        "romfs_size": packed_size,
        "romfs_sha256": packed_sha,
        "romfs_file_count": len(entries),
        "dlc_romfs_bin": str(dlc_packed_bin) if dlc_packed_bin else None,
    }


def generate_modules_c(
    layout: list[tuple[str, int, int]],
    linked: list[str],
    hashes: dict[str, str],
    paths: dict[str, str | Path] | None = None,
    target: str = PORT_SLUG,
    expected: dict | None = None,
    port_ver: str | None = None,
) -> str:
    resolved_paths = {k: str(v) for k, v in (paths or ps5_paths_for_storage("/data")).items()}
    display = (expected or {}).get("display_version") or "1.0.0"
    ver_str = port_ver if port_ver is not None else port_version()

    lines = [
        "// Module glue generated by scripts/build_port_ps5.py; do not edit.",
        '#include "dispatch.h"',
        '#include "host.h"',
        '#include "layout.h"',
        "",
    ]
    for name, base, size in layout:
        u = name.upper()
        lines.append(
            f"_Static_assert(MOD_{u}_BASE == {base:#x}ull && MOD_{u}_SIZE == {size:#x}ull, "
            f'"layout.h and layout.json disagree on {name}");'
        )
    lines += ["", "const RtLayoutEntry rt_layout[] = {"]
    for name, _, _ in layout:
        lines.append(f'    {{"{name}", MOD_{name.upper()}_BASE, MOD_{name.upper()}_SIZE}},')
    lines += ["};", f"const int rt_layout_count = {len(layout)};", ""]

    for name in linked:
        lines += [
            f"extern const uint64_t {name}_fn_addrs[];",
            f"extern const GuestFn {name}_fn_ptrs[];",
            f"extern const uint64_t {name}_fn_count;",
        ]
    lines += ["", "int rt_linked_modules(RtModule *out, int max) {", "    int n = 0;"]
    for name in linked:
        u = name.upper()
        lines.append(
            f'    if (n < max) out[n++] = (RtModule){{"{name}", MOD_{u}_BASE, MOD_{u}_SIZE, '
            f"{name}_fn_addrs, {name}_fn_ptrs, {name}_fn_count}};"
        )
    lines += ["    return n;", "}", ""]

    lines += ["const RtFileHash rt_exefs_sha256[] = {"]
    for fname, digest in sorted(hashes.items()):
        lines.append(f"    {{{c_string(fname)}, {c_string(digest)}}},")
    lines += ["};", f"const int rt_exefs_sha256_count = {len(hashes)};", ""]

    for key in ("exefs", "romfs", "profile"):
        lines.append(f"const char rt_default_{key}[] = {c_string(resolved_paths[key])};")
    lines += [
        "const int rt_game_version = 0;",
        f"const char rt_game_target[] = {c_string(target)};",
        f"const char rt_game_display[] = {c_string(display)};",
        f"const char rt_port_version[] = {c_string(ver_str)};",
        "",
    ]
    return "\n".join(lines)


def build_ninja_for_chunks(
    gen_dir: Path,
    out_dir: Path,
    mods: dict[str, list[Path]],
    modules_c: Path,
    pool_depth: int,
    target_flags: list[str],
    *,
    staged_headers_dir: Path,
    clang_path: Path | None = None,
    extra_includes: list[Path] | None = None,
) -> tuple[str, list[Path]]:
    clang = clang_path or (TOOLS_DIR / "clang")
    inc_flags = [
        "-isystem",
        cmd_arg(str(staged_headers_dir)),
        "-I",
        cmd_arg(str(PS5_DIR)),
        "-I",
        cmd_arg(str(PS5_INCLUDE_DIR)),
        "-I",
        cmd_arg(str(UPSTREAM_RUNTIME)),
        "-I",
        cmd_arg(str(gen_dir)),
    ]
    if extra_includes:
        for inc in extra_includes:
            inc_flags.extend(["-I", cmd_arg(str(inc))])

    cflags = [
        *(cmd_arg(f) for f in target_flags),
        *(cmd_arg(d) for d in build_runtime_ps5.port_c_defines()),
        "-march=znver2",
        "-ffp-contract=off",
        "-O2",
        "-ffunction-sections",
        "-fdata-sections",
        "-DPORT_PS5=1",
        "-D_setjmp=setjmp",
        *GEN_WARN_FLAGS,
        *inc_flags,
    ]

    lines = [
        "# Generated by scripts/build_port_ps5.py; do not edit.",
        "ninja_required_version = 1.10",
        f"builddir = {ninja_path(out_dir)}",
        f"cc = {cmd_arg(clang.as_posix())}",
        f'cflags = {" ".join(cflags)}',
        "",
        "pool gen",
        f"  depth = {max(1, pool_depth)}",
        "",
        "rule cc_gen",
        "  command = $cc $cflags -MD -MF $out.d -c $in -o $out",
        "  deps = gcc",
        "  depfile = $out.d",
        "  description = CC $in",
        "",
    ]

    objs: list[Path] = []
    for mod, files in mods.items():
        for src in files:
            obj = out_dir / "obj" / mod / f"{src.stem}.o"
            lines.append(f"build {ninja_path(obj)}: cc_gen {ninja_path(src)}")
            lines.append("  pool = gen")
            objs.append(obj)

    mod_obj = out_dir / "obj" / f"{modules_c.stem}.o"
    lines.append(f"build {ninja_path(mod_obj)}: cc_gen {ninja_path(modules_c)}")
    lines.append("  pool = gen")
    objs.append(mod_obj)

    lines.append("build all_objs: phony " + " ".join(ninja_path(o) for o in objs))
    lines.append("default all_objs")
    lines.append("")
    return "\n".join(lines), objs


def _run_tool(cmd: list[str], what: str) -> subprocess.CompletedProcess[str]:
    print(f"[ps5] {what}: {' '.join(cmd[:6])}{' ...' if len(cmd) > 6 else ''}")
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        if res.stdout:
            print(res.stdout[-2000:], file=sys.stderr)
        if res.stderr:
            print(res.stderr[-2000:], file=sys.stderr)
        raise SystemExit(f"{what} failed (rc={res.returncode})")
    return res


def link_and_package(
    build_dir: Path,
    out_dir: Path,
    mode: str,
    runtime_lib: Path,
    obj_paths: list[Path],
    kit_data: dict[str, Any],
    *,
    storage_root: str = "/data",
) -> Path:
    lld = TOOLS_DIR / "ld.lld"
    nm = TOOLS_DIR / "llvm-nm"
    native_tool = TOOLS_DIR / "ps5-native-tool"
    for tool in (lld, nm, native_tool):
        if not tool.is_file():
            raise FileNotFoundError(f"Missing PS5 SDK tool: {tool}")

    place = lambda s: s.replace("{kit}", str(KIT_DIR))
    lk = kit_data["link"]
    sdk_lib = KIT_DIR / "sdk" / "target" / "lib"
    stubs = [str(KIT_DIR / "lib" / "stubs" / n) for n in ("libSceAgc.so", "libSceAgcDriver.so")]
    opus_objs = sorted(str(p) for p in (KIT_DIR / "obj").glob("opus_*.o"))
    ffmpeg_libs: list[str] = []
    if mode == "vulkan" and (KIT_DIR / "lib" / "libavcodec.a").is_file():
        ffmpeg_libs = [
            "--start-group",
            str(KIT_DIR / "lib" / "libavcodec.a"),
            str(KIT_DIR / "lib" / "libdav1d.a"),
            str(KIT_DIR / "lib" / "libavutil.a"),
            "--end-group",
        ]
    zstd_lib = KIT_DIR / "lib" / "libzstd.a"
    extra_archives = [str(zstd_lib)] if zstd_lib.is_file() else []

    mode_tag = "" if mode == "headless" else f"-{mode}"
    elf = build_dir / f"llvm-pie{mode_tag}.elf"
    link_map = build_dir / f"{PORT_SLUG}{mode_tag}.map"
    linker_script = PS5_DIR / "ps5-port.ld"

    link_args = (
        [
            "-m",
            "elf_x86_64",
            "-pie",
            "--eh-frame-hdr",
            "-z",
            "max-page-size=0x4000",
            "-mllvm",
            "-emulated-tls",
            "-T",
            str(linker_script),
            "-L",
            str(KIT_DIR / "link" / "native"),
        ]
        + [place(a) for a in lk["flags"]]
        + list(build_runtime_ps5.PS5_LOWLEVEL_WRAP_FLAGS)
        + [
            "--version-script",
            str(KIT_DIR / "link" / "native" / "app-symbols.map"),
            "--exclude-libs=ALL",
            "--gc-sections",
            "-e",
            "_start",
            f"-Map={link_map}",
            "-o",
            str(elf),
            str(KIT_DIR / "obj" / "app_crt.o"),
            *(str(o) for o in obj_paths),
            "--whole-archive",
            str(runtime_lib),
            "--no-whole-archive",
            *opus_objs,
            *extra_archives,
            *ffmpeg_libs,
        ]
        + stubs
        + [place(a) for a in lk["inputs"]]
        + ["--as-needed"]
        + sorted(str(sdk_lib / f) for f in os.listdir(sdk_lib) if f.endswith(".so"))
        + ["--hash-style=gnu"]
    )

    rsp_path = build_dir / f"link{mode_tag}.rsp"
    _run_tool([str(lld), write_rsp(rsp_path, link_args)], f"ld.lld link {elf.name}")

    exported = set((KIT_DIR / "link" / "exported.txt").read_text(encoding="utf-8").split())

    def undefined(kinds: tuple[str, ...]) -> list[str]:
        out = subprocess.run(
            [str(nm), "-D", "--undefined-only", str(elf)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        syms: set[str] = set()
        for line in out.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] in kinds:
                syms.add(parts[1].split("@")[0])
        return sorted(syms)

    weak_unexported = [s for s in undefined(("w", "v")) if s not in exported]
    if weak_unexported:
        link_args_weak = link_args + [f"--defsym={s}=0" for s in weak_unexported]
        _run_tool([str(lld), write_rsp(rsp_path, link_args_weak)], "re-link resolving weak symbols")

    unresolved = [s for s in undefined(("U",)) if s not in exported]
    if unresolved:
        print("ERROR: unresolved U imports outside exported.txt:", file=sys.stderr)
        for sym in unresolved[:40]:
            print(f"  {sym}", file=sys.stderr)
        raise SystemExit(1)
    print("[ps5] Dynamic import check passed: 0 unresolved U imports outside exported.txt")

    out_dir.mkdir(parents=True, exist_ok=True)
    eboot_elf = build_dir / f"eboot{mode_tag}.elf.new"
    eboot_bin = out_dir / "eboot.bin"

    _run_tool(
        [
            str(native_tool),
            "link",
            "--in",
            str(elf),
            "--out",
            str(eboot_elf),
            "--stub-dir",
            str(sdk_lib),
            "--stub",
            str(KIT_DIR / "lib" / "stubs" / "libSceAgc.so"),
            "--stub",
            str(KIT_DIR / "lib" / "stubs" / "libSceAgcDriver.so"),
            "--module-sdk",
            "0x02000009",
            "--companion-sdk",
            "0x08050001",
            "--file-name",
            "eboot.elf",
        ],
        "ps5-native-tool link",
    )
    _run_tool(
        [
            str(native_tool),
            "self",
            "--sign",
            "--in",
            str(eboot_elf),
            "--out",
            str(eboot_bin),
            "--magic",
            "0x1D3D154F",
        ],
        "ps5-native-tool self --sign",
    )
    inspect_res = _run_tool(
        [str(native_tool), "self", "--inspect", "--file", str(eboot_bin)],
        "ps5-native-tool self --inspect",
    )
    inspect_text = f"{inspect_res.stdout}\n{inspect_res.stderr}".strip()
    print(inspect_text)
    if not re.search(r"\bvalid\b", inspect_text, re.IGNORECASE) or re.search(
        r"\binvalid\b", inspect_text, re.IGNORECASE
    ):
        raise RuntimeError(f"Signed FSELF failed inspection:\n{inspect_text}")

    sce_mod_out = out_dir / "sce_module"
    sce_sys_out = out_dir / "sce_sys"
    sce_mod_out.mkdir(parents=True, exist_ok=True)
    sce_sys_out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(KIT_DIR / "title" / "sce_module" / "libc.prx", sce_mod_out / "libc.prx")

    concept_digits = "".join(ch for ch in TITLE_ID if ch.isdigit()) or "99299"
    clean_tag = re.sub(r"[^A-Z0-9]", "", PORT_SLUG.upper())[:12].ljust(4, "X")
    param = json.loads((KIT_DIR / "title" / "sce_sys" / "param.json").read_text(encoding="utf-8-sig"))
    param["titleId"] = TITLE_ID
    param["conceptId"] = concept_digits[-5:]
    param["contentId"] = f"UP9000-{TITLE_ID}_00-PS5{clean_tag}0000001"[:36]
    param["attribute3"] = 0x140040
    kernel_cfg = param.setdefault("kernel", {})
    kernel_cfg["flexibleMemorySize"] = FLEXIBLE_MEMORY_BYTES
    kernel_cfg["cpuPageTableSize"] = 134217728
    kernel_cfg["gpuPageTableSize"] = 67108864
    suffix = " (Headless)" if mode == "headless" else ""
    display_title = f"{APP_TITLE}{suffix}"
    param["localizedParameters"] = {
        "defaultLanguage": "en-US",
        "en-US": {"titleName": display_title},
        "es-MX": {"titleName": display_title},
        "es-ES": {"titleName": display_title},
    }
    write_if_changed(sce_sys_out / "param.json", json.dumps(param, indent=2) + "\n")
    if not (sce_sys_out / "icon0.png").is_file():
        build_smoke_ps5.write_port_placeholder_icon(sce_sys_out / "icon0.png", width=512, height=512)

    if (build_dir / "romfs-index.bin").is_file():
        shutil.copy2(build_dir / "romfs-index.bin", out_dir / "romfs-index.bin")
    if (build_dir / "aoc-0" / "aoc-index.bin").is_file():
        (out_dir / "aoc-0").mkdir(parents=True, exist_ok=True)
        shutil.copy2(build_dir / "aoc-0" / "aoc-index.bin", out_dir / "aoc-0" / "aoc-index.bin")

    if mode == "vulkan":
        caps_path = gen_ps5_ini.DEFAULT_CAPS_PATH
        if not caps_path.is_file():
            raise FileNotFoundError(f"Missing verified PS5 Vulkan caps JSON: {caps_path}")
        caps_data = json.loads(caps_path.read_text(encoding="utf-8"))
        ini_text = gen_ps5_ini.generate_ps5_ini(
            caps=caps_data,
            res="2560x1440",
            hz=60,
            frame_gen="fsr3",
            storage_root=storage_root,
        )
        write_if_changed(out_dir / INI_NAME, ini_text)
        print(f"[ps5] Bundled {out_dir / INI_NAME} from {caps_path.name} (storage={storage_root})")

    return eboot_bin


def build_port(
    game_dir: Path,
    mode: str = "headless",
    out_dir: Path | None = None,
    jobs: int | None = None,
    force_lift: bool = False,
    skip_romfs_index: bool = False,
    pack_romfs: bool | None = None,
    include_dlc: bool = False,
    storage_root: str = "/data",
) -> Path:
    t0 = time.monotonic()
    if mode not in ("headless", "vulkan"):
        raise ValueError(f"Unsupported mode: {mode}")

    resolved_game = game_dir.resolve()
    if not resolved_game.is_dir():
        raise SystemExit(f"Game directory does not exist: {resolved_game}")

    exefs_dir, _, _, _ = discover_game_paths(resolved_game)

    kit_json_path = KIT_DIR / "kit.json"
    if not kit_json_path.is_file():
        raise FileNotFoundError(f"Missing PS5 SDK kit.json: {kit_json_path}")
    kit_data = json.loads(kit_json_path.read_text(encoding="utf-8"))
    place = lambda s: s.replace("{kit}", str(KIT_DIR))
    target_flags = [place(f) for f in kit_data["target_flags"]]

    ninja_bin = shutil.which("ninja")
    if not ninja_bin:
        raise FileNotFoundError("ninja not found on PATH")

    job_count = jobs if jobs and jobs > 0 else default_jobs()
    work_root = _writable_work_root(out_dir=out_dir)
    build_dir = work_root / "build" / PORT_SLUG
    gen_dir = build_dir / "gen"
    resolved_out = (
        out_dir.expanduser().resolve()
        if out_dir is not None
        else work_root / "out" / (f"{TITLE_ID}-headless" if mode == "headless" else TITLE_ID)
    )

    expected_candidates = sorted((UPSTREAM_TOOLS / "data").glob("expected-*.json")) if (UPSTREAM_TOOLS / "data").is_dir() else []
    patches_candidates = sorted(UPSTREAM_RECOMP.glob("patches-*.txt")) if UPSTREAM_RECOMP.is_dir() else []

    expected_data, exefs_hashes = validate_exefs(exefs_dir, expected_candidates[0] if expected_candidates else None)
    print(f"[exefs] Validated {len(exefs_hashes)} files in {exefs_dir}")

    run_lift(
        exefs_dir,
        gen_dir,
        DEFAULT_MODULES,
        jobs=job_count,
        patches_txt=patches_candidates[0] if patches_candidates else None,
        force=force_lift,
    )

    idx_bin = build_dir / "romfs-index.bin"
    cfg_h = build_dir / "romfs_config.h"
    meta_json = build_dir / "romfs_meta.json"
    if skip_romfs_index:
        if idx_bin.is_file() and cfg_h.is_file():
            print(f"[romfs] --skip-romfs-index: reusing existing {idx_bin}")
        else:
            romfs_index.write_placeholder(build_dir)
            print("[romfs] --skip-romfs-index: wrote placeholder romfs_config.h")
    else:
        cached_ok = False
        if not force_lift and idx_bin.is_file() and cfg_h.is_file() and meta_json.is_file():
            try:
                prev = json.loads(meta_json.read_text(encoding="utf-8"))
                cached_ok = prev.get("game_dir") == str(resolved_game)
            except (OSError, ValueError):
                cached_ok = False
        if cached_ok:
            print(f"[romfs] Reusing cached {idx_bin}")
        else:
            build_merged_romfs_index(resolved_game, build_dir)

    should_pack_romfs = (mode == "vulkan") if pack_romfs is None else bool(pack_romfs)
    if should_pack_romfs and not skip_romfs_index:
        stage_packed_game_files(resolved_game, resolved_out, build_dir, include_dlc=include_dlc)

    layout = read_layout(gen_dir)
    mods = {m: chunk_files(gen_dir, m) for m in DEFAULT_MODULES}
    modules_c = build_dir / "modules.c"
    write_if_changed(
        modules_c,
        generate_modules_c(
            layout=layout,
            linked=list(DEFAULT_MODULES),
            hashes=exefs_hashes,
            paths=ps5_paths_for_storage(storage_root),
            target=PORT_SLUG,
            expected=expected_data,
        ),
    )

    build_root = work_root / "build"
    runtime_lib = build_runtime_ps5.build_runtime(
        mode=mode,
        jobs=job_count,
        force=False,
        gen_dir=gen_dir,
        romfs_config=cfg_h,
        build_root=build_root,
    )

    staged_headers_dir = build_runtime_ps5.ensure_staged_headers(build_root / "ps5-headers")
    ninja_text, obj_paths = build_ninja_for_chunks(
        gen_dir=gen_dir,
        out_dir=build_dir,
        mods=mods,
        modules_c=modules_c,
        pool_depth=job_count,
        target_flags=target_flags,
        staged_headers_dir=staged_headers_dir,
    )
    ninja_file = build_dir / "build.ninja"
    write_if_changed(ninja_file, ninja_text)

    total_chunks = sum(len(v) for v in mods.values())
    print(f"[compile] Building {total_chunks} lifted C units + modules.c with ninja -j {job_count}...")
    t_cc = time.monotonic()
    res = subprocess.run([ninja_bin, "-f", str(ninja_file), "-j", str(job_count)], cwd=work_root, check=False)
    if res.returncode != 0:
        raise SystemExit(f"ninja compile failed (rc={res.returncode})")
    print(f"[compile] Finished {len(obj_paths)} objects in {time.monotonic() - t_cc:.1f}s")

    eboot_bin = link_and_package(
        build_dir=build_dir,
        out_dir=resolved_out,
        mode=mode,
        runtime_lib=runtime_lib,
        obj_paths=obj_paths,
        kit_data=kit_data,
        storage_root=storage_root,
    )
    eboot_size = eboot_bin.stat().st_size
    eboot_sha = file_sha256(eboot_bin)
    print(
        f"[ok] Built signed PS5 FSELF ({APP_TITLE}): {eboot_bin} ({eboot_size:,} bytes, "
        f"{eboot_size / (1024 * 1024):.2f} MiB, sha256={eboot_sha}) in {time.monotonic() - t0:.1f}s"
    )
    return eboot_bin


EOW_MODULES: tuple[tuple[str, int], ...] = (
    ("main", 0x7000000000),
    ("subsdk0", 0x7008000000),
    ("subsdk1", 0x700A000000),
    ("sdk", 0x700C000000),
)


def compute_eow_gamelib_id(gen_cflags: list[str]) -> str:
    """Compute GAMELIB_ID matching EoWRecomp Makefile (generator + runtime headers + flags)."""
    h = hashlib.sha256()
    rel_files = (
        "tools/gen.py",
        "tools/lifter.py",
        "tools/analyze.py",
        "tools/nso.py",
        "tools/passes.py",
        "tools/patches.py",
        "tools/simd_c.py",
        "tools/gamelib_entry.c",
        "runtime/hle/hle_symbols.txt",
        "runtime/cpu.h",
        "runtime/simd.h",
        "runtime/simd_fp.h",
        "runtime/gamelib.h",
        "runtime/modules.h",
    )
    for rel in rel_files:
        p = UPSTREAM_ROOT / rel
        if p.is_file():
            h.update(p.read_bytes())
    h.update((" ".join(gen_cflags) + "\n").encode("utf-8"))
    return h.hexdigest()[:16]


def run_eow_codegen(
    exefs_dir: Path,
    gen_dir: Path,
    *,
    force: bool = False,
    python_bin: str | None = None,
) -> dict[str, list[Path]]:
    """Run EoWRecomp tools/gen.py --simd c for all 4 Switch modules (main, subsdk0, subsdk1, sdk)."""
    gen_py = UPSTREAM_TOOLS / "gen.py"
    hle_txt = UPSTREAM_RUNTIME / "hle" / "hle_symbols.txt"
    if not gen_py.is_file():
        raise FileNotFoundError(f"Missing EoWRecomp codegen script: {gen_py}")
    if not hle_txt.is_file():
        raise FileNotFoundError(f"Missing EoWRecomp HLE symbols list: {hle_txt}")

    py = python_bin or sys.executable
    py_paths = [UPSTREAM_TOOLS]
    for dep_dir in (PROJECT_ROOT / "pydeps", PROJECT_ROOT / "_pydeps"):
        if dep_dir.is_dir():
            py_paths.append(dep_dir)
    env = _upstream_python_env(py_paths)
    mods: dict[str, list[Path]] = {}

    for mod_name, base_addr in EOW_MODULES:
        nso_path = exefs_dir / mod_name
        if not nso_path.is_file():
            raise FileNotFoundError(f"Missing required Switch ExeFS NSO module: {nso_path}")
        mod_out = gen_dir / mod_name
        existing = sorted(mod_out.glob("*.c")) if mod_out.is_dir() else []
        if existing and not force:
            print(f"[gen] Reusing {len(existing)} cached C chunks for {mod_name} in {mod_out}")
            mods[mod_name] = existing
            continue
        mod_out.mkdir(parents=True, exist_ok=True)
        cmd = [
            py,
            str(gen_py),
            mod_name,
            str(nso_path),
            hex(base_addr),
            str(mod_out),
            "--hle",
            str(hle_txt),
            "--simd",
            "c",
        ]
        print(f"[gen] Lifting {mod_name} @ {hex(base_addr)} -> {mod_out}")
        res = subprocess.run(cmd, cwd=UPSTREAM_TOOLS, env=env, check=False)
        if res.returncode != 0:
            raise SystemExit(f"gen.py failed for {mod_name} (rc={res.returncode})")
        generated = sorted(mod_out.glob("*.c"))
        if not generated:
            raise SystemExit(f"gen.py produced no C files for {mod_name} in {mod_out}")
        mods[mod_name] = generated
    return mods


def build_eow_ninja(
    gen_dir: Path,
    build_dir: Path,
    mods: dict[str, list[Path]],
    main_obj: Path,
    pool_depth: int,
    target_flags: list[str],
    *,
    staged_headers_dir: Path,
    clang_path: Path | None = None,
) -> tuple[str, list[Path], str]:
    """Emit Ninja build rules for EoWRecomp lifted C chunks + tools/gamelib_entry.c."""
    clang = clang_path or (TOOLS_DIR / "clang")
    gen_cflags = [
        *(cmd_arg(f) for f in target_flags),
        "-march=znver2",
        "-ffp-contract=off",
        "-O1",
        "-ffunction-sections",
        "-fdata-sections",
        "-DPORT_PS5=1",
        *GEN_WARN_FLAGS,
        "-isystem",
        cmd_arg(str(staged_headers_dir)),
        "-I",
        cmd_arg(str(PS5_DIR)),
        "-I",
        cmd_arg(str(PS5_INCLUDE_DIR)),
        "-I",
        cmd_arg(str(UPSTREAM_RUNTIME)),
    ]
    gamelib_id = compute_eow_gamelib_id(gen_cflags)
    gamelib_entry = UPSTREAM_TOOLS / "gamelib_entry.c"
    if not gamelib_entry.is_file():
        raise FileNotFoundError(f"Missing EoWRecomp gamelib_entry.c: {gamelib_entry}")

    lines = [
        "# Generated by scripts/build_port_ps5.py (EoWRecomp PS5); do not edit.",
        "ninja_required_version = 1.10",
        f"builddir = {ninja_path(build_dir)}",
        f"cc = {cmd_arg(clang.as_posix())}",
        f'cflags = {" ".join(gen_cflags)}',
        f'gamelib_id_flag = -DGAMELIB_ID=\\"{gamelib_id}\\"',
        "",
        "pool gen",
        f"  depth = {max(1, pool_depth)}",
        "",
        "rule cc_gen",
        "  command = $cc $cflags -MD -MF $out.d -c $in -o $out",
        "  deps = gcc",
        "  depfile = $out.d",
        "  description = CC $in",
        "",
        "rule cc_entry",
        "  command = $cc $cflags $gamelib_id_flag -MD -MF $out.d -c $in -o $out",
        "  deps = gcc",
        "  depfile = $out.d",
        "  description = CC $in",
        "",
    ]

    objs: list[Path] = [main_obj]
    # Rule 12c: Longest Processing Time (LPT) order — schedule largest generated chunks first
    # so heavy TUs never form a single-core tail at the end of parallel compilation.
    chunk_items: list[tuple[int, str, Path]] = []
    for mod, files in mods.items():
        for src in files:
            try:
                sz = src.stat().st_size
            except OSError:
                sz = 0
            chunk_items.append((sz, mod, src))
    chunk_items.sort(key=lambda item: (-item[0], item[1], item[2].name))
    for _, mod, src in chunk_items:
        obj = build_dir / "obj" / mod / f"{src.stem}.o"
        lines.append(f"build {ninja_path(obj)}: cc_gen {ninja_path(src)}")
        lines.append("  pool = gen")
        objs.append(obj)

    entry_obj = build_dir / "obj" / "gamelib_entry.o"
    lines.append(f"build {ninja_path(entry_obj)}: cc_entry {ninja_path(gamelib_entry)}")
    lines.append("  pool = gen")
    objs.append(entry_obj)

    lines.append("build all_objs: phony " + " ".join(ninja_path(o) for o in objs if o != main_obj))
    lines.append("default all_objs")
    lines.append("")
    return "\n".join(lines), objs, gamelib_id


def compile_eow_main_obj(build_dir: Path, mode: str, kit_data: dict[str, Any], staged_headers_dir: Path) -> Path:
    """Compile staged EoWRecomp runtime/main.c into a PS5 object file without mutating upstream."""
    clang = TOOLS_DIR / "clang"
    place = lambda s: s.replace("{kit}", str(KIT_DIR))
    target_flags = [place(f) for f in kit_data["target_flags"]]

    stage_dir = build_dir / "stage"
    src_main = UPSTREAM_RUNTIME / "main.c"
    staged_main = build_runtime_ps5.stage_ps5_branded_source(src_main, "main.c", stage_dir)
    # On PS5, probe "game" if "extracted" does not exist in <data_root>.
    main_txt = staged_main.read_text(encoding="utf-8")
    old_root_line = 'const char *root = "extracted";  // (in the data root)'
    if old_root_line in main_txt:
        new_root_line = (
            'setvbuf(stderr, NULL, _IONBF, 0);\n'
            '    fprintf(stderr, "[eow-ps5] main: entering rt_paths_init\\n");\n'
            '    const char *root = "extracted";  // (in the data root)'
        )
        main_txt = "#include <sys/stat.h>\n" + main_txt.replace(old_root_line, new_root_line, 1)
    old_paths_line = 'rt_paths_init();  // the data root becomes the working directory (runtime/paths.h)'
    if old_paths_line in main_txt:
        new_paths_line = (
            'rt_paths_init();  // the data root becomes the working directory (runtime/paths.h)\n'
            '    static char _ps5_game_root[1200];\n'
            '    char _ps5_probe[1300];\n'
            '    struct stat _ps5_st;\n'
            '    snprintf(_ps5_probe, sizeof _ps5_probe, "%s/extracted/exefs/main", rt_data_root());\n'
            '    if (stat(_ps5_probe, &_ps5_st) == 0) {\n'
            '        snprintf(_ps5_game_root, sizeof _ps5_game_root, "%s/extracted", rt_data_root());\n'
            '        root = _ps5_game_root;\n'
            '    } else {\n'
            '        snprintf(_ps5_probe, sizeof _ps5_probe, "%s/game/exefs/main", rt_data_root());\n'
            '        if (stat(_ps5_probe, &_ps5_st) == 0) {\n'
            '            snprintf(_ps5_game_root, sizeof _ps5_game_root, "%s/game", rt_data_root());\n'
            '            root = _ps5_game_root;\n'
            '        } else if (stat("/app0/game/exefs/main", &_ps5_st) == 0) {\n'
            '            snprintf(_ps5_game_root, sizeof _ps5_game_root, "/app0/game");\n'
            '            root = _ps5_game_root;\n'
            '        }\n'
            '    }\n'
            '    fprintf(stderr, "[eow-ps5] main: rt_paths_init ok, root=%s\\n", root);'
        )
        main_txt = main_txt.replace(old_paths_line, new_paths_line, 1)
    old_ui_line = 'ui_window_init();'
    if old_ui_line in main_txt:
        main_txt = main_txt.replace(
            old_ui_line,
            'fprintf(stderr, "[eow-ps5] main: calling ui_window_init()\\n");\n        ui_window_init();\n        fprintf(stderr, "[eow-ps5] main: ui_window_init() ok, calling boot(%s)\\n", root);',
            1,
        )
        staged_main = stage_dir / "main.c"
        write_if_changed(staged_main, main_txt)
    inc_dir = build_dir / "inc"
    build_runtime_ps5.generate_eow_generated_headers(inc_dir)

    obj = build_dir / f"eow_main_{mode}.o"
    obj.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(clang),
        *target_flags,
        *build_runtime_ps5.port_c_defines(),
        "-march=znver2",
        "-ffp-contract=off",
        "-O2",
        "-ffunction-sections",
        "-fdata-sections",
        "-fno-strict-aliasing",
        "-Wno-format",
        "-DEOW_RUNTIME=1",
        "-DPORT_PS5=1",
        *(["-DPORT_PS5_VULKAN=1"] if mode == "vulkan" else []),
        "-isystem",
        str(staged_headers_dir),
        f"-I{inc_dir}",
        f"-I{PS5_DIR}",
        f"-I{PS5_INCLUDE_DIR}",
        f"-I{UPSTREAM_RUNTIME}",
        f"-I{UPSTREAM_RUNTIME / 'nvn'}",
        "-c",
        str(staged_main),
        "-o",
        str(obj),
    ]
    _run_tool(cmd, f"compile staged main.c ({mode})")
    return obj


def bundle_system_font(out_dir: Path) -> Path | None:
    """Copy DejaVuSans.ttf into *out_dir* so runtime/hle/pl.c always finds a system font on PS5."""
    dst = out_dir / "DejaVuSans.ttf"
    if dst.is_file() and dst.stat().st_size > 0:
        return dst
    candidates = (
        PROJECT_ROOT / "ps5" / "DejaVuSans.ttf",
        Path("/usr/share/fonts/TTF/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf"),
    )
    for src in candidates:
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            print(f"[font] Bundled {src} -> {dst}")
            return dst
    raise FileNotFoundError(
        "DejaVuSans.ttf not found (checked bundled ps5/DejaVuSans.ttf and /usr/share/fonts); "
        "install ttf-dejavu / fonts-dejavu-core so HLE font service can boot on PS5."
    )


def pack_shader_cache(spv_dir: Path, pack_path: Path) -> int:
    """Pack all <16-hex>.spv files in *spv_dir* into a sorted EOWS v1 single-file pack."""
    entries: list[tuple[int, Path, int]] = []
    for p in spv_dir.iterdir():
        if p.suffix != ".spv" or len(p.stem) != 16:
            continue
        try:
            h = int(p.stem, 16)
        except ValueError:
            continue
        sz = p.stat().st_size
        if sz < 20 or (sz & 3) != 0:
            continue
        entries.append((h, p, sz))
    entries.sort(key=lambda e: e[0])
    if not entries:
        return 0

    pack_path.parent.mkdir(parents=True, exist_ok=True)
    header_size = 16
    index_size = len(entries) * 24
    offset = header_size + index_size
    tmp = pack_path.with_suffix(".pack.tmp")
    with open(tmp, "wb") as out:
        out.write(struct.pack("<4sIII", b"EOWS", 1, len(entries), 0))
        for h, _, sz in entries:
            out.write(struct.pack("<QQII", h, offset, sz, 0))
            offset += sz
        for _, p, _ in entries:
            out.write(p.read_bytes())
    os.replace(tmp, pack_path)
    return len(entries)


def prewarm_eow_shaders(
    romfs_dir: Path,
    build_dir: Path,
    work_root: Path,
    out_dir: Path,
    jobs: int,
) -> Path | None:
    """Compile Maxwell -> GLSL -> SPIR-V offline on the host and pack into out_dir/shader-cache/shader-cache.pack."""
    prewarm_src = PROJECT_ROOT / "scripts" / "eow_shader_prewarm.c"
    if not prewarm_src.is_file():
        return None
    clang = shutil.which("clang") or (str(TOOLS_DIR / "clang") if (TOOLS_DIR / "clang").is_file() else None)
    if not clang:
        print("[warn] Clang not found on PATH or ps5-sdk/tools/bin; skipping offline shader pre-warm.", file=sys.stderr)
        return None

    inc_dir = build_dir / "inc"
    build_runtime_ps5.generate_eow_generated_headers(inc_dir)
    prewarm_bin = build_dir / "eow_shader_prewarm"
    deps = (
        prewarm_src,
        UPSTREAM_RUNTIME / "nvn" / "shader_prep.c",
        UPSTREAM_RUNTIME / "nvn" / "maxwell" / "translate.c",
        inc_dir / "shader_variants.inc",
    )
    need_cc = not prewarm_bin.is_file() or any(
        d.is_file() and d.stat().st_mtime > prewarm_bin.stat().st_mtime for d in deps
    )
    if need_cc:
        shaderc_flags = ["-lshaderc_shared"]
        try:
            pc_out = subprocess.check_output(
                ["pkg-config", "--libs", "shaderc"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            if pc_out:
                shaderc_flags = pc_out.split()
        except (OSError, subprocess.SubprocessError):
            pass
        cmd = [
            clang,
            "-O2",
            f"-I{UPSTREAM_RUNTIME}",
            f"-I{inc_dir}",
            str(prewarm_src),
            str(UPSTREAM_RUNTIME / "nvn" / "shader_prep.c"),
            str(UPSTREAM_RUNTIME / "nvn" / "maxwell" / "translate.c"),
            *shaderc_flags,
            "-lpthread",
            "-lm",
            "-lzstd",
            "-o",
            str(prewarm_bin),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            print(
                f"[warn] Could not build host eow_shader_prewarm (install shaderc / libshaderc_shared): {res.stderr.strip()}",
                file=sys.stderr,
            )
            return None

    spv_work_dir = work_root / "shader-cache-spv"
    spv_work_dir.mkdir(parents=True, exist_ok=True)
    pack_path = out_dir / "shader-cache" / "shader-cache.pack"
    if (
        pack_path.is_file()
        and pack_path.stat().st_size > 1024
        and pack_path.stat().st_mtime >= prewarm_bin.stat().st_mtime
        and not any(d.is_file() and d.stat().st_mtime > pack_path.stat().st_mtime for d in deps)
    ):
        pack_mib = pack_path.stat().st_size / (1024 * 1024)
        print(f"[shaders] Reusing up-to-date offline shader pack: {pack_path} ({pack_mib:.1f} MiB)")
        return pack_path

    print(f"[shaders] Pre-warming SPIR-V cache offline from {romfs_dir} (-j {jobs})...")
    t_pw = time.monotonic()
    res = subprocess.run([str(prewarm_bin), str(romfs_dir), str(spv_work_dir), str(jobs)], check=False)
    if res.returncode != 0:
        print(f"[warn] eow_shader_prewarm exited with rc={res.returncode}", file=sys.stderr)
        return None

    spv_count = pack_shader_cache(spv_work_dir, pack_path)
    if spv_count:
        pack_mib = pack_path.stat().st_size / (1024 * 1024)
        print(
            f"[shaders] Packed {spv_count} pre-compiled SPIR-V shaders -> {pack_path} "
            f"({pack_mib:.1f} MiB) in {time.monotonic() - t_pw:.1f}s"
        )
        return pack_path
    return None


def stage_eow_exefs(exefs_dir: Path, out_dir: Path) -> Path:
    """Stage ExeFS modules into out_dir/game/exefs/ for PS5RecompHub loose & .ffpkg deployment."""
    dst_dir = out_dir / "game" / "exefs"
    dst_dir.mkdir(parents=True, exist_ok=True)
    staged = 0
    for src in sorted(exefs_dir.iterdir()):
        if not src.is_file():
            continue
        dst = dst_dir / src.name
        if dst.is_file() and dst.stat().st_size == src.stat().st_size and dst.stat().st_mtime >= src.stat().st_mtime:
            staged += 1
            continue
        dst.unlink(missing_ok=True)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
        staged += 1
    print(f"[exefs] Staged {staged} ExeFS files -> {dst_dir}")
    return dst_dir


def build_eow_romfs_bin(romfs_dir: Path, build_dir: Path, out_dir: Path) -> Path | None:
    """Build Nintendo Switch RomFS image (out_dir/game/romfs.bin) from loose romfs/ using upstream romfs_build.c."""
    out_bin = out_dir / "game" / "romfs.bin"
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    legacy_top = out_dir / "romfs.bin"
    if not out_bin.is_file() and legacy_top.is_file() and legacy_top.stat().st_size > 1024 * 1024:
        os.replace(legacy_top, out_bin)
        print(f"[romfs] Migrated existing {legacy_top} -> {out_bin} ({out_bin.stat().st_size / (1024**3):.2f} GiB)")
        return out_bin
    if out_bin.is_file() and out_bin.stat().st_size > 1024 * 1024:
        legacy_top.unlink(missing_ok=True)
        print(f"[romfs] Reusing existing {out_bin} ({out_bin.stat().st_size / (1024**3):.2f} GiB)")
        return out_bin

    # If user already has romfs.bin next to romfs/, link/copy it directly.
    sibling_bin = romfs_dir.parent / "romfs.bin"
    if sibling_bin.is_file() and sibling_bin.stat().st_size > 1024 * 1024:
        try:
            os.link(sibling_bin, out_bin)
        except OSError:
            shutil.copy2(sibling_bin, out_bin)
        print(f"[romfs] Staged existing {sibling_bin} -> {out_bin} ({out_bin.stat().st_size / (1024**3):.2f} GiB)")
        return out_bin

    romfs_build_c = UPSTREAM_RUNTIME / "romfs_build.c"
    if not romfs_build_c.is_file():
        return None
    clang = shutil.which("clang") or shutil.which("cc")
    if not clang:
        raise RuntimeError("Host C compiler ('clang' or 'cc') is required to build romfs.bin")

    tool_c = build_dir / "eow_romfs_pack_main.c"
    tool_bin = build_dir / "eow_romfs_pack"
    if not tool_bin.is_file() or romfs_build_c.stat().st_mtime > tool_bin.stat().st_mtime:
        tool_c.parent.mkdir(parents=True, exist_ok=True)
        tool_c.write_text(
            '#include <stdio.h>\n'
            '#include "romfs_build.h"\n'
            'int main(int argc, char **argv) {\n'
            '    if (argc < 3) return 2;\n'
            '    char why[512] = {0};\n'
            '    if (!romfs_build(argv[1], argv[2], NULL, why, sizeof(why))) {\n'
            '        fprintf(stderr, "romfs_build failed: %s\\n", why);\n'
            '        return 1;\n'
            '    }\n'
            '    return 0;\n'
            '}\n',
            encoding="utf-8",
        )
        res = subprocess.run(
            [clang, "-O2", f"-I{UPSTREAM_RUNTIME}", str(tool_c), str(romfs_build_c), "-o", str(tool_bin)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Failed to compile host eow_romfs_pack: {res.stderr}")

    print(f"[romfs] Packing loose {romfs_dir} -> {out_bin} ...")
    t0 = time.monotonic()
    tmp_bin = out_bin.parent / "romfs.bin.tmp"
    tmp_bin.unlink(missing_ok=True)
    res = subprocess.run([str(tool_bin), str(romfs_dir), str(tmp_bin)], check=False)
    if res.returncode != 0 or not tmp_bin.is_file():
        tmp_bin.unlink(missing_ok=True)
        raise RuntimeError(f"eow_romfs_pack failed (rc={res.returncode})")
    os.replace(tmp_bin, out_bin)
    print(f"[romfs] Packed {out_bin} ({out_bin.stat().st_size / (1024**3):.2f} GiB) in {time.monotonic() - t0:.1f}s")
    return out_bin


def build_eow_port(
    game_dir: Path,
    mode: str = "vulkan",
    out_dir: Path | None = None,
    jobs: int | None = None,
    force_lift: bool = False,
    storage_root: str = "/mnt/ext1",
    skip_shader_prewarm: bool = False,
    eboot_only: bool = False,
) -> Path:
    """End-to-end EoWRecomp PS5 build: lift 4 NSO modules -> ninja cross-compile -> static link signed FSELF."""
    t0 = time.monotonic()
    kit_json_path = KIT_DIR / "kit.json"
    if not kit_json_path.is_file():
        raise FileNotFoundError(f"Missing PS5 SDK kit.json: {kit_json_path}")
    kit_data = json.loads(kit_json_path.read_text(encoding="utf-8"))
    place = lambda s: s.replace("{kit}", str(KIT_DIR))
    target_flags = [place(f) for f in kit_data["target_flags"]]

    ninja_bin = shutil.which("ninja")
    if not ninja_bin:
        raise SystemExit("Missing 'ninja' build tool in PATH.")

    exefs_dir, base_romfs, _, _ = discover_game_paths(game_dir.expanduser().resolve())
    work_root = _writable_work_root(out_dir)
    build_root = work_root / "build"
    gen_dir = build_root / "generated"
    build_dir = build_root / f"port-{mode}"
    resolved_out = (out_dir if out_dir is not None else PROJECT_ROOT / "out" / f"{TITLE_ID}-{mode}").resolve()
    build_dir.mkdir(parents=True, exist_ok=True)

    # Rule 12c: run Python codegen in its own subprocesses FIRST, then compute clang jobs
    # from live MemAvailable after codegen RAM has been reclaimed by the OS.
    mods = run_eow_codegen(exefs_dir, gen_dir, force=force_lift)
    job_count = jobs if jobs is not None else default_jobs()
    runtime_lib = build_runtime_ps5.build_runtime(
        mode=mode,
        jobs=job_count,
        force=False,
        build_root=build_root,
    )
    staged_headers_dir = build_runtime_ps5.ensure_staged_headers(build_root / "ps5-headers")
    main_obj = compile_eow_main_obj(build_dir, mode, kit_data, staged_headers_dir)

    ninja_text, obj_paths, gamelib_id = build_eow_ninja(
        gen_dir=gen_dir,
        build_dir=build_dir,
        mods=mods,
        main_obj=main_obj,
        pool_depth=job_count,
        target_flags=target_flags,
        staged_headers_dir=staged_headers_dir,
    )
    ninja_file = build_dir / "build.ninja"
    write_if_changed(ninja_file, ninja_text)

    total_chunks = sum(len(v) for v in mods.values())
    print(f"[compile] Building {total_chunks} lifted EoW C chunks + gamelib_entry.c (id={gamelib_id}) with ninja -j {job_count}...")
    t_cc = time.monotonic()
    res = subprocess.run([ninja_bin, "-f", str(ninja_file), "-j", str(job_count)], cwd=work_root, check=False)
    if res.returncode != 0:
        raise SystemExit(f"ninja compile failed (rc={res.returncode})")
    print(f"[compile] Finished {len(obj_paths)} objects in {time.monotonic() - t_cc:.1f}s")

    eboot_bin = link_and_package(
        build_dir=build_dir,
        out_dir=resolved_out,
        mode=mode,
        runtime_lib=runtime_lib,
        obj_paths=obj_paths,
        kit_data=kit_data,
        storage_root=storage_root,
    )
    bundle_system_font(resolved_out)
    if not eboot_only:
        stage_eow_exefs(exefs_dir, resolved_out)
        if mode == "vulkan" and base_romfs is not None and base_romfs.is_dir():
            build_eow_romfs_bin(base_romfs, build_dir, resolved_out)
            ps_keep = resolved_out / "romfs-patches-ps" / "region_common" / "ui" / "Keep.arc"
            ps_main = resolved_out / "romfs-patches-ps" / "region_common" / "ui" / "GameMain.arc"
            ps_pic = resolved_out / "romfs-patches-ps" / "region_common" / "ui" / "Pictogram.bffnt"
            if not (ps_keep.is_file() and ps_main.is_file() and ps_pic.is_file()):
                try:
                    import eow_ps_prompts
                    eow_ps_prompts.generate_eow_ps_prompts(base_romfs, resolved_out)
                except Exception as exc:
                    print(f"[warn] DualSense button prompt overlay skipped: {exc}", file=sys.stderr)
            if not skip_shader_prewarm:
                prewarm_eow_shaders(base_romfs, build_dir, work_root, resolved_out, job_count)
    else:
        print("[fast-update] --eboot-only enabled: skipping game/exefs, romfs.bin, prompts, and shader prewarm.")

    eboot_size = eboot_bin.stat().st_size
    print(
        f"[ok] Built signed PS5 FSELF ({APP_TITLE}): {eboot_bin} "
        f"({eboot_size / (1024 * 1024):.2f} MiB, gamelib_id={gamelib_id}) in {time.monotonic() - t0:.1f}s"
    )
    return eboot_bin


def build_eow_runtime_link_check(
    mode: str = "vulkan",
    out_dir: Path | None = None,
    jobs: int | None = None,
    storage_root: str = "/mnt/ext1",
) -> Path:
    """Empirically verify that staged EoWRecomp main.c + libeowrt_ps5.a link into a valid signed PS5 FSELF."""
    t0 = time.monotonic()
    kit_json_path = KIT_DIR / "kit.json"
    if not kit_json_path.is_file():
        raise FileNotFoundError(f"Missing PS5 SDK kit.json: {kit_json_path}")
    kit_data = json.loads(kit_json_path.read_text(encoding="utf-8"))

    job_count = jobs if jobs is not None else default_jobs()
    work_root = _writable_work_root(out_dir)
    build_root = work_root / "build"
    build_dir = build_root / f"link-check-{mode}"
    resolved_out = (out_dir if out_dir is not None else build_root / f"link-check-{mode}-out").resolve()
    build_dir.mkdir(parents=True, exist_ok=True)

    runtime_lib = build_runtime_ps5.build_runtime(
        mode=mode,
        jobs=job_count,
        force=False,
        build_root=build_root,
    )
    staged_headers_dir = build_runtime_ps5.ensure_staged_headers(build_root / "ps5-headers")
    main_obj = compile_eow_main_obj(build_dir, mode, kit_data, staged_headers_dir)

    eboot_bin = link_and_package(
        build_dir=build_dir,
        out_dir=resolved_out,
        mode=mode,
        runtime_lib=runtime_lib,
        obj_paths=[main_obj],
        kit_data=kit_data,
        storage_root=storage_root,
    )
    eboot_size = eboot_bin.stat().st_size
    print(
        f"[ok] Runtime link-check FSELF ({mode}): {eboot_bin} "
        f"({eboot_size / (1024 * 1024):.2f} MiB) in {time.monotonic() - t0:.1f}s"
    )
    return eboot_bin


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"Lift, cross-compile, and sign {APP_TITLE} for PS5.")
    parser.add_argument("--game-dir", type=Path, default=None, help=f"External game directory (or {ENV_PREFIX}_GAME_DIR).")
    parser.add_argument("--mode", choices=("headless", "vulkan"), default="headless", help="Runtime backend mode.")
    parser.add_argument("--out-dir", type=Path, default=None, help=f"Output package directory (default: out/{TITLE_ID}).")
    parser.add_argument("--jobs", type=int, default=None, help="Parallel lift/compile jobs.")
    parser.add_argument("--force-lift", action="store_true", help="Force re-running tools/gen.py and RomFS scan.")
    parser.add_argument("--skip-romfs-index", action="store_true", help="Skip RomFS scan and reuse/emit placeholder.")
    parser.add_argument("--skip-shader-prewarm", action="store_true", help="Skip offline host Maxwell->SPIR-V shader pre-warming.")
    parser.add_argument("--eboot-only", action="store_true", help="Fast Update: build/sign eboot.bin only (skip romfs.bin, prompts, and shaders).")
    parser.add_argument("--pack-romfs", action=argparse.BooleanOptionalAction, default=None, help="Pack merged RomFS + ExeFS.")
    parser.add_argument("--include-dlc", action="store_true", help="Pack optional DLC into aoc-0/romfs.bin.")
    parser.add_argument("--storage", choices=SUPPORTED_STORAGE_ROOTS, default="/data", help="PS5 storage root.")
    parser.add_argument("--runtime-link-check", action="store_true", help="Link staged main.c + runtime archive into a signed PS5 FSELF (no game files needed).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.runtime_link_check:
        build_eow_runtime_link_check(
            mode=args.mode,
            out_dir=args.out_dir,
            jobs=args.jobs,
            storage_root=args.storage,
        )
        return 0
    game_val = args.game_dir or (Path(env_get("GAME_DIR")) if env_get("GAME_DIR") else None)
    if game_val is None:
        raise SystemExit(f"Pass --game-dir <path> or set {ENV_PREFIX}_GAME_DIR environment variable.")
    if (UPSTREAM_TOOLS / "gen.py").is_file():
        build_eow_port(
            game_dir=game_val,
            mode=args.mode,
            out_dir=args.out_dir,
            jobs=args.jobs,
            force_lift=args.force_lift,
            storage_root=args.storage,
            skip_shader_prewarm=args.skip_shader_prewarm,
            eboot_only=args.eboot_only,
        )
        return 0
    build_port(
        game_dir=game_val,
        mode=args.mode,
        out_dir=args.out_dir,
        jobs=args.jobs,
        force_lift=args.force_lift,
        skip_romfs_index=args.skip_romfs_index,
        pack_romfs=args.pack_romfs,
        include_dlc=args.include_dlc,
        storage_root=args.storage,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
