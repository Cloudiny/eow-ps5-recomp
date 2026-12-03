# ps5-switch-recomp-template — Bilingual ES/EN PyQt6 GUI (Obsidian & Gold theme).
# SPDX-License-Identifier: GPL-3.0-or-later
"""Parameterized PyQt6 desktop GUI for building, artworking, and save-safe PS5 FTP deployment."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from builder import (
    APP_NAME,
    APP_TITLE,
    ENV_PREFIX,
    INI_NAME,
    PROJECT_ROOT,
    TITLE_ID,
    __version__,
    env_get,
)
from builder.artwork import ArtworkOptions, generate_port_artwork
from builder.bc7_dds import generate_ps5_home_dds
from builder.ffpkg import build_ffpkg
from builder.cli import (
    _run_logged,
    collect_readiness,
    default_cli_prompts_dir,
    default_shaders_dir,
    default_title_dir,
    format_check_report,
    resolve_sdk_dir,
    resolve_upstream_root,
    run_build_pipeline,
    writable_work_root,
)
from builder.ftp_deploy import (
    STORAGE_LABELS,
    deploy_full_title,
    discover_ps5_storages,
    normalize_storage_root,
    prompts_dir_name_for_layout,
    storage_paths,
)
from builder.game_source import resolve_game_source

UI_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "title": f"{APP_TITLE} — {APP_NAME} v{__version__} ({TITLE_ID})",
        "banner_title": APP_TITLE.upper(),
        "subtitle": "Native PS5 Fat/Slim Packager & Save-Safe FTP Deployer",
        "badge": f"{TITLE_ID}  ·  v{__version__}",
        "lang_label": "Language:",
        "tab_main": "Build && PS5 Deploy",
        "tab_art": "PS5 Cover && Logo",
        "grp_paths": "1. Game Source (Folder or Archive) && Output",
        "game_dir": "Game Dump (Folder / File):",
        "game_placeholder": "Select extracted folder OR .nup / .nx / .xci / .nsp / .zip / .7z / .tar.gz",
        "browse_folder": "Folder...",
        "browse_file": "File...",
        "keys_file": "prod.keys (only .xci/.nsp):",
        "keys_placeholder": "Optional — auto-detected from ~/.switch/prod.keys",
        "browse": "Browse...",
        "title_dir": "PS5 Output Bundle:",
        "grp_cfg": "2. Display, Frame Gen && DualSense Prompts",
        "res": "Resolution:",
        "hz": "Refresh Rate (Hz):",
        "fg": "Frame Generation:",
        "fg_off": "Off",
        "fg_fsr3": "2x (AMD FSR 3.1)",
        "fg_tooltip": "60 Hz outputs 30 real -> 60 FPS (smooth 2x pacing); 120 Hz interpolates up to 60 -> 120 FPS.",
        "prompts_layout": "Prompt Layout:",
        "prompt_western": "PS5 Standard (✕ Confirm / ○ Cancel)",
        "prompt_nintendo": "Nintendo Layout (○ Confirm / ✕ Cancel)",
        "prompts_tooltip": "Generates DualSense button prompt overlays and sets Confirm/Cancel layout.",
        "grp_art": "Custom PS5 Cover && Logo Artwork (Optional — Never Bundled)",
        "cover_img": "Cover Image (PNG/JPG):",
        "logo_img": "Logo Image (PNG):",
        "art_auto_note": "Auto-fitted internally for PS5 Home Screen (icon0.png, pic0, pic1 + 4K BC7 DDS).",
        "btn_artwork": "Apply Artwork",
        "grp_ftp": "3. PS5 FTP Deployment (Protected: {data_root}/saves/)",
        "host": "PS5 IP / Host:",
        "port": "FTP Port:",
        "storage": "PS5 Storage:",
        "detect_storage": "Detect PS5 Drives...",
        "conn_eyebrow": "PLAYSTATION 5  ·  FTPSRV",
        "conn_title": "Connect to your PS5",
        "conn_desc": "Start ftpsrv on your PS5 to detect M.2 NVMe / USB drives and deploy directly.",
        "conn_pick_storage": "Storage detected — choose where to install game & saves:",
        "conn_use_storage": "Use selected storage",
        "conn_probe_btn": "Connect & Scan Drives",
        "conn_scanning": "Probing PS5 FTP storage roots...",
        "conn_found": "PS5 connected ({n} storage drives detected).",
        "conn_cancel": "Cancel",
        "dry_run": "Dry Run (no network)",
        "force": "Force re-upload (ignore SIZE)",
        "ftp_mandatory_note": (
            f"Mandatory bundle: deploys eboot.bin -> {{title_root}} and shader-cache/, "
            f"PS prompts & {INI_NAME} -> {{data_root}} (skips unchanged files by SIZE)."
        ),
        "btn_check": "Check Environment",
        "btn_build": "Build PS5 Bundle",
        "btn_prompts": "Generate PS Prompts",
        "btn_ffpkg": "Pack .ffpkg (ShadowMount+)",
        "btn_deploy": "Deploy to PS5 (FTP)",
        "grp_log": "Live Build && Deployment Log",
        "need_game": "Select a valid game dump folder or supported container/archive file first.",
        "need_host": "Enter a PS5 IP/hostname (or enable Dry Run).",
        "busy": "Another operation is currently running.",
        "done": "Operation completed successfully.",
        "failed": "Operation failed:",
        "missing_pyqt6": (
            "PyQt6 is not installed. Install it (e.g. `pip install PyQt6`) to launch the GUI, "
            "or use `python3 -m builder.cli --help`."
        ),
    },
    "es": {
        "title": f"{APP_TITLE} — Constructor {APP_NAME} v{__version__} ({TITLE_ID})",
        "banner_title": APP_TITLE.upper(),
        "subtitle": "Empaquetador Nativo PS5 Fat/Slim y Despliegue FTP Seguro",
        "badge": f"{TITLE_ID}  ·  v{__version__}",
        "lang_label": "Idioma:",
        "tab_main": "Compilación y Despliegue PS5",
        "tab_art": "Portada y Logo PS5",
        "grp_paths": "1. Origen del Juego (Carpeta o Archivo) y Salida",
        "game_dir": "Juego (Carpeta / Archivo):",
        "game_placeholder": "Elige carpeta descomprimida O archivo .nup / .nx / .xci / .nsp / .zip / .7z / .tar.gz",
        "browse_folder": "Carpeta...",
        "browse_file": "Archivo...",
        "keys_file": "prod.keys (solo .xci/.nsp):",
        "keys_placeholder": "Opcional — detección automática en ~/.switch/prod.keys",
        "browse": "Examinar...",
        "title_dir": "Paquete de Salida PS5:",
        "grp_cfg": "2. Pantalla, Frame Gen y Prompts DualSense",
        "res": "Resolución:",
        "hz": "Frecuencia (Hz):",
        "fg": "Generación de Cuadros:",
        "fg_off": "Desactivado",
        "fg_fsr3": "2x (AMD FSR 3.1)",
        "fg_tooltip": "En 60 Hz muestra 30 reales -> 60 FPS (ritmo 2x estable); en 120 Hz interpola hasta 60 -> 120 FPS.",
        "prompts_layout": "Disposición de Botones:",
        "prompt_western": "Estándar PS5 (✕ Confirmar / ○ Cancelar)",
        "prompt_nintendo": "Estilo Nintendo (○ Confirmar / ✕ Cancelar)",
        "prompts_tooltip": "Genera los iconos DualSense y define el orden Confirmar/Cancelar.",
        "grp_art": "Portada y Logo PS5 Personalizados (Opcional — Nunca Empaquetados)",
        "cover_img": "Imagen de Portada (PNG/JPG):",
        "logo_img": "Imagen de Logo (PNG):",
        "art_auto_note": "Ajuste y centrado automáticos internos para PS5 Home Screen (icon0.png, pic0, pic1 + DDS BC7 4K).",
        "btn_artwork": "Aplicar Portada/Logo",
        "grp_ftp": "3. Despliegue FTP en PS5 (Protegido: {data_root}/saves/)",
        "host": "IP / Host de PS5:",
        "port": "Puerto FTP:",
        "storage": "Almacenamiento PS5:",
        "detect_storage": "Detectar en PS5...",
        "conn_eyebrow": "PLAYSTATION 5  ·  FTPSRV",
        "conn_title": "Conectar a tu PS5",
        "conn_desc": "Inicia ftpsrv en tu PS5 para detectar SSD M.2 / USB y desplegar directamente.",
        "conn_pick_storage": "Almacenamiento detectado — elige dónde instalar juego y partidas:",
        "conn_use_storage": "Usar este almacenamiento",
        "conn_probe_btn": "Conectar y Escanear",
        "conn_scanning": "Escaneando unidades FTP en PS5...",
        "conn_found": "PS5 conectada ({n} unidades detectadas).",
        "conn_cancel": "Cancelar",
        "dry_run": "Simulación Dry Run (sin red)",
        "force": "Forzar reenvío (ignorar SIZE)",
        "ftp_mandatory_note": (
            f"Envío obligatorio: instala eboot.bin -> {{title_root}} y shader-cache/, "
            f"prompts PS y {INI_NAME} -> {{data_root}} (omite iguales por SIZE)."
        ),
        "btn_check": "Verificar Entorno",
        "btn_build": "Compilar Paquete PS5",
        "btn_prompts": "Generar Prompts PS",
        "btn_ffpkg": "Empaquetar .ffpkg (ShadowMount+)",
        "btn_deploy": "Desplegar en PS5 (FTP)",
        "grp_log": "Registro de Compilación y Despliegue en Vivo",
        "need_game": "Selecciona primero una carpeta del juego o un archivo compatible (.nup/.nx/.xci/.nsp/.zip/.7z).",
        "need_host": "Ingresa la IP/host de tu PS5 (o activa Dry Run).",
        "busy": "Ya hay una operación en curso.",
        "done": "Operación completada correctamente.",
        "failed": "La operación falló:",
        "missing_pyqt6": (
            "PyQt6 no está instalado. Instálalo (p. ej. `pip install PyQt6`) para abrir la GUI, "
            "o usa `python3 -m builder.cli --help`."
        ),
    },
}

PORT_STYLESHEET = """
/* Echoes of Wisdom PS5 Builder — Tri Wisdom Teal & Echo Gold Theme */
QMainWindow { background-color: #07161c; }
QWidget {
    color: #eef7f4;
    font-family: 'Segoe UI', 'SF Pro Text', 'Inter', 'Ubuntu', 'Noto Sans', sans-serif;
    font-size: 12.5px;
}
QLabel { background: transparent; color: #d5ece6; font-weight: 500; }
#BannerCard {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0f2c36, stop:0.55 #0b2028, stop:1 #16142c);
    border: 1px solid #2a7f78;
    border-radius: 10px;
}
#BannerTitle {
    background: transparent; color: #f2c96b;
    font-family: 'Cinzel', 'Georgia', 'DejaVu Serif', serif;
    font-size: 19px; font-weight: 800; letter-spacing: 1.4px;
}
#BannerSubtitle { background: transparent; color: #9be7da; font-size: 12.5px; font-weight: 500; }
#VersionBadgePill {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #143b45, stop:1 #0b222a);
    border: 1px solid #2ee6c5; border-radius: 12px; color: #5ef2d6;
    font-family: 'Cinzel', 'Georgia', 'DejaVu Serif', serif;
    font-size: 11px; font-weight: 700; letter-spacing: 0.9px; padding: 4px 12px;
}
QGroupBox {
    background-color: #0b1f27; border: 1px solid #1e565a; border-radius: 9px;
    margin-top: 11px; padding: 10px 12px 9px 12px; font-size: 12.5px; font-weight: 800;
    color: #f2c96b; letter-spacing: 0.3px;
}
QGroupBox::title {
    subcontrol-origin: margin; subcontrol-position: top left; left: 12px; top: 1px;
    padding: 0 7px; background-color: #07161c; color: #5ef2d6;
}
QTabWidget::pane {
    background-color: #07161c; border: 1px solid #1e565a;
    border-radius: 0px 9px 9px 9px; top: -1px; padding: 8px;
}
QTabBar::tab {
    background-color: #0c242d; border: 1px solid #1e565a; border-bottom: none;
    border-top-left-radius: 7px; border-top-right-radius: 7px;
    padding: 7px 20px; margin-right: 4px; font-size: 12.5px; font-weight: 700; color: #9ec4be;
}
QTabBar::tab:hover { background-color: #143a44; color: #ffffff; }
QTabBar::tab:selected {
    background-color: #143a44; border: 1px solid #2ee6c5;
    border-bottom: 1px solid #143a44; color: #f2c96b;
}
QLineEdit, QComboBox, QSpinBox {
    background-color: #061217; border: 1px solid #1e565a; border-radius: 5px;
    padding: 5px 10px; min-height: 20px; color: #eef7f4;
    selection-background-color: #20a894; selection-color: #ffffff;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 1px solid #2ee6c5; background-color: #0a1d24; }
QComboBox QAbstractItemView {
    background-color: #0a1d24; border: 1px solid #2ee6c5;
    selection-background-color: #20a894; selection-color: #ffffff; color: #eef7f4; padding: 4px;
}
QPlainTextEdit {
    background-color: #050f13; border: 1px solid #19444a; border-radius: 6px;
    padding: 8px 10px; color: #d5ece6;
    font-family: 'JetBrains Mono', 'Cascadia Mono', 'DejaVu Sans Mono', monospace;
    font-size: 11.5px;
}
QCheckBox { background: transparent; color: #d5ece6; spacing: 8px; padding: 3px 2px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid #2a7f78; background-color: #061217;
}
QCheckBox::indicator:checked { background-color: #2ee6c5; border: 1px solid #f2c96b; }
QPushButton {
    background-color: #12343e; border: 1px solid #2a7f78; border-radius: 6px;
    padding: 7px 14px; min-height: 20px; font-size: 12.5px; font-weight: 700; color: #eef7f4;
}
QPushButton:hover { background-color: #1a4956; border-color: #5ef2d6; color: #ffffff; }
QPushButton:disabled { color: #5f7c78; background-color: #0b1b21; border-color: #163338; }
QPushButton#primaryBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #26b8a0, stop:0.5 #1c9683, stop:1 #136e61);
    border: 1px solid #f2c96b; border-radius: 7px; padding: 9px 18px;
    font-size: 13px; font-weight: 800; color: #ffffff; letter-spacing: 0.4px;
}
QPushButton#primaryBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2ee6c5, stop:0.5 #20a894, stop:1 #168070);
    border: 1px solid #ffffff;
}
"""

try:
    from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QThread, pyqtSignal
    from PyQt6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QFileDialog,
        QFrame,
        QGridLayout,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QPlainTextEdit,
        QPushButton,
        QSpinBox,
        QTabWidget,
        QVBoxLayout,
        QWidget,
    )

    _IMPORT_OK = True
except ImportError:
    _IMPORT_OK = False
    QDialog = object  # type: ignore[assignment,misc]
    QMainWindow = object  # type: ignore[assignment,misc]
    QThread = object  # type: ignore[assignment,misc]
    QWidget = object  # type: ignore[assignment,misc]


def _import_pyqt6():
    from PyQt6 import QtCore, QtWidgets  # noqa: PLC0415

    return QtCore, QtWidgets


if _IMPORT_OK:

    class _ConsoleCrestWidget(QWidget):
        """Universal Obsidian & Gold PS5 x Switch geometric crest."""

        def __init__(self, parent: QWidget | None = None) -> None:
            super().__init__(parent)
            self.setFixedSize(48, 44)

        def paintEvent(self, event: Any) -> None:  # noqa: N802
            del event
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            grad = QLinearGradient(QPointF(4, 4), QPointF(44, 40))
            grad.setColorAt(0.0, QColor("#f5c451"))
            grad.setColorAt(1.0, QColor("#9f6818"))
            hex_path = QPainterPath()
            for idx, (px, py) in enumerate(((24, 4), (42, 13), (42, 31), (24, 40), (6, 31), (6, 13))):
                if idx == 0:
                    hex_path.moveTo(px, py)
                else:
                    hex_path.lineTo(px, py)
            hex_path.closeSubpath()
            painter.setPen(QPen(QColor("#e5ab47"), 2.0))
            painter.setBrush(QColor("#20170f"))
            painter.drawPath(hex_path)
            painter.setPen(QPen(QColor("#f5c451"), 1.6))
            painter.setBrush(grad)
            painter.drawEllipse(QRectF(15, 13, 18, 18))
            painter.end()

    def _make_ps_button_icon(shape: str, size: int = 20) -> QIcon:
        px = QPixmap(size, size)
        px.fill(Qt.GlobalColor.transparent)
        painter = QPainter(px)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(255, 255, 255, 55), 1.0))
        painter.setBrush(QColor("#18100a"))
        painter.drawEllipse(QRectF(1.0, 1.0, size - 2.0, size - 2.0))
        c = size / 2.0
        r = size * 0.27
        if shape == "square":
            painter.setPen(QPen(QColor("#e882b8"), 2.0))
            painter.drawRoundedRect(QRectF(c - r, c - r, r * 2.0, r * 2.0), 1.4, 1.4)
        elif shape == "triangle":
            painter.setPen(QPen(QColor("#46d6a6"), 2.0))
            tri = QPainterPath()
            tri.moveTo(c, c - r * 1.12)
            tri.lineTo(c + r * 1.08, c + r * 0.88)
            tri.lineTo(c - r * 1.08, c + r * 0.88)
            tri.closeSubpath()
            painter.drawPath(tri)
        elif shape == "circle":
            painter.setPen(QPen(QColor("#f66c60"), 2.0))
            painter.drawEllipse(QRectF(c - r, c - r, r * 2.0, r * 2.0))
        elif shape == "cross":
            painter.setPen(QPen(QColor("#70b4fc"), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(c - r, c - r), QPointF(c + r, c + r))
            painter.drawLine(QPointF(c + r, c - r), QPointF(c - r, c + r))
        painter.end()
        return QIcon(px)

    class _BuilderWorker(QThread):
        log_line = pyqtSignal(str)
        finished_ok = pyqtSignal(str)
        finished_err = pyqtSignal(str)

        def __init__(self, fn: Callable[[Callable[[str], None]], str]) -> None:
            super().__init__()
            self._fn = fn

        def run(self) -> None:
            try:
                summary = self._fn(self.log_line.emit)
                self.finished_ok.emit(summary)
            except Exception as exc:  # noqa: BLE001
                self.finished_err.emit(str(exc))

    class _ConnectPs5Dialog(QDialog):
        """Obsidian & Gold dialog to probe ftpsrv and pick PS5 target storage."""

        def __init__(
            self,
            parent: QWidget | None = None,
            *,
            lang: str = "en",
            initial_host: str = "",
            initial_port: int = 2121,
            initial_storage: str = "/data",
            probe_fn: Callable[[str, int], list[tuple[str, str, str]]] | None = None,
        ) -> None:
            super().__init__(parent)
            self._lang = lang if lang in UI_STRINGS else "en"
            self._probe_fn = probe_fn or (lambda h, p: discover_ps5_storages(h, p, timeout=6.0))
            self.selected_host = initial_host.strip()
            self.selected_port = initial_port
            self.selected_storage = normalize_storage_root(initial_storage)
            self._detected: list[tuple[str, str, str]] = [("/data", *STORAGE_LABELS["/data"])]
            self._probe_worker: _BuilderWorker | None = None
            self._awaiting_confirm = False

            t = UI_STRINGS[self._lang]
            self.setWindowTitle(t["conn_title"])
            self.setModal(True)
            self.setMinimumWidth(480)
            self.setStyleSheet(PORT_STYLESHEET)

            outer = QVBoxLayout(self)
            outer.setContentsMargins(16, 16, 16, 16)
            card = QFrame()
            card.setObjectName("BannerCard")
            lay = QVBoxLayout(card)
            lay.setContentsMargins(18, 16, 18, 16)
            lay.setSpacing(10)

            eyebrow = QLabel(t["conn_eyebrow"])
            eyebrow.setStyleSheet("color: #f5c451; font-size: 11px; font-weight: 800; letter-spacing: 1px;")
            lay.addWidget(eyebrow)
            title = QLabel(t["conn_title"])
            title.setObjectName("BannerTitle")
            lay.addWidget(title)
            desc = QLabel(t["conn_desc"])
            desc.setObjectName("BannerSubtitle")
            desc.setWordWrap(True)
            lay.addWidget(desc)

            row_grid = QGridLayout()
            row_grid.setSpacing(8)
            row_grid.addWidget(QLabel(t["host"]), 0, 0)
            self.txt_ip = QLineEdit(initial_host.strip() or "192.168.1.50")
            row_grid.addWidget(self.txt_ip, 1, 0)
            row_grid.addWidget(QLabel(t["port"]), 0, 1)
            self.spn_ftp_port = QSpinBox()
            self.spn_ftp_port.setRange(1, 65535)
            self.spn_ftp_port.setValue(initial_port)
            self.spn_ftp_port.setFixedWidth(100)
            row_grid.addWidget(self.spn_ftp_port, 1, 1)
            row_grid.setColumnStretch(0, 1)
            lay.addLayout(row_grid)

            self.storage_panel = QWidget()
            sp_lay = QVBoxLayout(self.storage_panel)
            sp_lay.setContentsMargins(0, 4, 0, 0)
            sp_lay.setSpacing(6)
            lbl_pick = QLabel(t["conn_pick_storage"])
            lbl_pick.setWordWrap(True)
            sp_lay.addWidget(lbl_pick)
            self.cmb_detected = QComboBox()
            for storage_root, (lbl_es, lbl_en) in STORAGE_LABELS.items():
                self.cmb_detected.addItem(lbl_es if self._lang == "es" else lbl_en, storage_root)
            sp_lay.addWidget(self.cmb_detected)
            self.storage_panel.hide()
            lay.addWidget(self.storage_panel)

            self.lbl_status = QLabel("")
            self.lbl_status.setWordWrap(True)
            self.lbl_status.setStyleSheet("color: #f5c451; font-size: 12px;")
            lay.addWidget(self.lbl_status)

            btn_bar = QHBoxLayout()
            self.btn_cancel = QPushButton(t["conn_cancel"])
            self.btn_cancel.clicked.connect(self.reject)
            self.btn_go = QPushButton(t["conn_probe_btn"])
            self.btn_go.setObjectName("primaryBtn")
            self.btn_go.clicked.connect(self._on_go)
            btn_bar.addWidget(self.btn_cancel)
            btn_bar.addStretch(1)
            btn_bar.addWidget(self.btn_go)
            lay.addLayout(btn_bar)
            outer.addWidget(card)

        def _on_go(self) -> None:
            if self._awaiting_confirm:
                self.selected_host = self.txt_ip.text().strip()
                self.selected_port = int(self.spn_ftp_port.value())
                self.selected_storage = normalize_storage_root(str(self.cmb_detected.currentData() or "/data"))
                self.accept()
                return
            host = self.txt_ip.text().strip()
            port = int(self.spn_ftp_port.value())
            if not host:
                self.lbl_status.setText(UI_STRINGS[self._lang]["need_host"])
                return
            self.btn_go.setEnabled(False)
            self.lbl_status.setText(UI_STRINGS[self._lang]["conn_scanning"])

            def _scan(log: Callable[[str], None]) -> str:
                del log
                self._detected = self._probe_fn(host, port)
                return str(len(self._detected))

            worker = _BuilderWorker(_scan)
            worker.finished_ok.connect(self._on_scan_ok)
            worker.finished_err.connect(self._on_scan_err)
            self._probe_worker = worker
            worker.start()

        def _on_scan_ok(self, count_str: str) -> None:
            self.btn_go.setEnabled(True)
            t = UI_STRINGS[self._lang]
            self.cmb_detected.clear()
            roots = [r for r, _, _ in self._detected]
            for root, lbl_es, lbl_en in self._detected:
                self.cmb_detected.addItem(lbl_es if self._lang == "es" else lbl_en, root)
            prefer = (
                self.selected_storage
                if self.selected_storage in roots
                else ("/mnt/ext1" if "/mnt/ext1" in roots else roots[0])
            )
            idx = self.cmb_detected.findData(prefer)
            self.cmb_detected.setCurrentIndex(idx if idx >= 0 else 0)
            self.storage_panel.show()
            self._awaiting_confirm = True
            self.btn_go.setText(t["conn_use_storage"])
            self.lbl_status.setStyleSheet("color: #6ce89c; font-size: 12px; font-weight: 700;")
            self.lbl_status.setText(t["conn_found"].format(n=count_str))

        def _on_scan_err(self, err: str) -> None:
            self.btn_go.setEnabled(True)
            self.lbl_status.setStyleSheet("color: #f66c60; font-size: 12px;")
            self.lbl_status.setText(f"{UI_STRINGS[self._lang]['failed']} {err}")


class PS5PortBuilderWindow(QMainWindow):
    """Main bilingual ES/EN PyQt6 window driven by port_config.json."""

    def __init__(self, lang: str = "en") -> None:
        if not _IMPORT_OK:
            raise RuntimeError(UI_STRINGS.get(lang, UI_STRINGS["en"])["missing_pyqt6"])
        super().__init__()
        self._lang = lang if lang in UI_STRINGS else "en"
        self._worker: Any | None = None
        self.resize(960, 900)
        self.setStyleSheet(PORT_STYLESHEET)
        self._init_ui()
        self.set_language(self._lang)

    def _init_ui(self) -> None:
        outer = QWidget(self)
        self.setCentralWidget(outer)
        outer_lay = QVBoxLayout(outer)
        outer_lay.setContentsMargins(14, 12, 14, 12)
        outer_lay.setSpacing(8)

        banner = QFrame()
        banner.setObjectName("BannerCard")
        banner_lay = QHBoxLayout(banner)
        banner_lay.setContentsMargins(16, 10, 16, 10)
        banner_lay.setSpacing(12)

        self.crest_widget = _ConsoleCrestWidget(banner)
        banner_lay.addWidget(self.crest_widget, 0, Qt.AlignmentFlag.AlignVCenter)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.lbl_banner_title = QLabel()
        self.lbl_banner_title.setObjectName("BannerTitle")
        self.lbl_subtitle = QLabel()
        self.lbl_subtitle.setObjectName("BannerSubtitle")
        title_col.addWidget(self.lbl_banner_title)
        title_col.addWidget(self.lbl_subtitle)
        banner_lay.addLayout(title_col, 1)

        right_col = QVBoxLayout()
        right_col.setSpacing(5)
        right_col.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_badge = QLabel()
        self.lbl_badge.setObjectName("VersionBadgePill")
        self.lbl_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right_col.addWidget(self.lbl_badge)

        lang_row = QHBoxLayout()
        lang_row.setSpacing(6)
        self.lbl_lang = QLabel()
        self.cmb_lang = QComboBox()
        self.cmb_lang.addItem("English (EN)", "en")
        self.cmb_lang.addItem("Español (ES)", "es")
        self.cmb_lang.setCurrentIndex(0 if self._lang == "en" else 1)
        self.cmb_lang.currentIndexChanged.connect(self._on_lang_changed)
        lang_row.addWidget(self.lbl_lang)
        lang_row.addWidget(self.cmb_lang)
        right_col.addLayout(lang_row)
        banner_lay.addLayout(right_col)
        outer_lay.addWidget(banner)

        self.tabs = QTabWidget(outer)
        outer_lay.addWidget(self.tabs, 3)

        tab_main = QWidget()
        root = QVBoxLayout(tab_main)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(8)

        tab_art = QWidget()
        art_tab_lay = QVBoxLayout(tab_art)
        art_tab_lay.setContentsMargins(6, 4, 6, 4)
        art_tab_lay.setSpacing(8)

        self.tabs.addTab(tab_main, "")
        self.tabs.addTab(tab_art, "")

        self.grp_paths = QGroupBox()
        paths_grid = QGridLayout(self.grp_paths)
        paths_grid.setHorizontalSpacing(10)
        paths_grid.setVerticalSpacing(8)
        paths_grid.setColumnStretch(1, 1)

        self.lbl_game_dir = QLabel()
        self.txt_game_dir = QLineEdit(env_get("GAME_DIR"))
        self.btn_browse_game = QPushButton()
        self.btn_browse_game.clicked.connect(self._browse_game_dir)
        self.btn_browse_game_file = QPushButton()
        self.btn_browse_game_file.clicked.connect(self._browse_game_file)

        self.lbl_keys_file = QLabel()
        default_keys = Path.home() / ".switch" / "prod.keys"
        self.txt_keys_file = QLineEdit(str(default_keys) if default_keys.is_file() else "")
        self.btn_browse_keys = QPushButton()
        self.btn_browse_keys.clicked.connect(self._browse_keys_file)

        self.lbl_title_dir = QLabel()
        self.txt_title_dir = QLineEdit(str(default_title_dir()))
        self.btn_browse_title = QPushButton()
        self.btn_browse_title.clicked.connect(self._browse_title_dir)

        paths_grid.addWidget(self.lbl_game_dir, 0, 0)
        paths_grid.addWidget(self.txt_game_dir, 0, 1)
        paths_grid.addWidget(self.btn_browse_game, 0, 2)
        paths_grid.addWidget(self.btn_browse_game_file, 0, 3)
        paths_grid.addWidget(self.lbl_keys_file, 1, 0)
        paths_grid.addWidget(self.txt_keys_file, 1, 1, 1, 2)
        paths_grid.addWidget(self.btn_browse_keys, 1, 3)
        paths_grid.addWidget(self.lbl_title_dir, 2, 0)
        paths_grid.addWidget(self.txt_title_dir, 2, 1, 1, 2)
        paths_grid.addWidget(self.btn_browse_title, 2, 3)
        root.addWidget(self.grp_paths)

        self.grp_cfg = QGroupBox()
        cfg_grid = QGridLayout(self.grp_cfg)
        cfg_grid.setHorizontalSpacing(12)
        cfg_grid.setVerticalSpacing(8)
        cfg_grid.setColumnStretch(1, 1)
        cfg_grid.setColumnStretch(3, 1)

        self.lbl_res = QLabel()
        self.cmb_res = QComboBox()
        self.cmb_res.addItems(["2560x1440", "1920x1080", "3840x2160"])

        self.lbl_hz = QLabel()
        self.cmb_hz = QComboBox()
        self.cmb_hz.addItems(["60", "120"])

        self.lbl_fg = QLabel()
        self.cmb_fg = QComboBox()
        self.cmb_fg.addItem("2x (AMD FSR 3.1)", "fsr3")
        self.cmb_fg.addItem("Off", "off")

        self.lbl_prompts_layout = QLabel()
        self.cmb_prompts_layout = QComboBox()
        self.cmb_prompts_layout.addItem("PS5 Standard (✕ Confirm / ○ Cancel)", "western")
        self.cmb_prompts_layout.addItem("Nintendo Layout (○ Confirm / ✕ Cancel)", "nintendo")

        cfg_grid.addWidget(self.lbl_res, 0, 0)
        cfg_grid.addWidget(self.cmb_res, 0, 1)
        cfg_grid.addWidget(self.lbl_hz, 0, 2)
        cfg_grid.addWidget(self.cmb_hz, 0, 3)
        cfg_grid.addWidget(self.lbl_fg, 1, 0)
        cfg_grid.addWidget(self.cmb_fg, 1, 1)
        cfg_grid.addWidget(self.lbl_prompts_layout, 1, 2)
        cfg_grid.addWidget(self.cmb_prompts_layout, 1, 3)
        root.addWidget(self.grp_cfg)

        self.grp_art = QGroupBox()
        art_grid = QGridLayout(self.grp_art)
        art_grid.setHorizontalSpacing(10)
        art_grid.setVerticalSpacing(10)
        art_grid.setColumnStretch(1, 1)

        self.lbl_cover_img = QLabel()
        self.txt_cover_img = QLineEdit()
        self.btn_browse_cover = QPushButton()
        self.btn_browse_cover.clicked.connect(self._browse_cover_img)

        self.lbl_logo_img = QLabel()
        self.txt_logo_img = QLineEdit()
        self.btn_browse_logo = QPushButton()
        self.btn_browse_logo.clicked.connect(self._browse_logo_img)

        self.lbl_art_auto = QLabel()
        self.lbl_art_auto.setStyleSheet("color: #9e917b; font-size: 11px;")
        self.lbl_art_auto.setWordWrap(True)

        art_grid.addWidget(self.lbl_cover_img, 0, 0)
        art_grid.addWidget(self.txt_cover_img, 0, 1)
        art_grid.addWidget(self.btn_browse_cover, 0, 2)
        art_grid.addWidget(self.lbl_logo_img, 1, 0)
        art_grid.addWidget(self.txt_logo_img, 1, 1)
        art_grid.addWidget(self.btn_browse_logo, 1, 2)
        art_grid.addWidget(self.lbl_art_auto, 2, 0, 1, 2)
        self.btn_artwork = QPushButton()
        self.btn_artwork.setObjectName("primaryBtn")
        self.btn_artwork.clicked.connect(self._run_artwork)
        art_grid.addWidget(self.btn_artwork, 2, 2)
        art_tab_lay.addWidget(self.grp_art)
        art_tab_lay.addStretch(1)

        self.grp_ftp = QGroupBox()
        ftp_grid = QGridLayout(self.grp_ftp)
        ftp_grid.setHorizontalSpacing(10)
        ftp_grid.setVerticalSpacing(8)
        ftp_grid.setColumnStretch(1, 2)
        ftp_grid.setColumnStretch(3, 1)

        self.lbl_host = QLabel()
        self.txt_host = QLineEdit(os.environ.get("PS5_HOST", ""))
        self.txt_host.setPlaceholderText("192.168.1.50")
        self.lbl_port = QLabel()
        self.spn_port = QSpinBox()
        self.spn_port.setRange(1, 65535)
        self.spn_port.setValue(2121)
        self.btn_detect_storage = QPushButton()
        self.btn_detect_storage.clicked.connect(self._open_connect_dialog)

        self.lbl_storage = QLabel()
        self.cmb_storage = QComboBox()
        for storage_root, (lbl_es, lbl_en) in STORAGE_LABELS.items():
            self.cmb_storage.addItem(lbl_es if self._lang == "es" else lbl_en, storage_root)
        self.cmb_storage.currentIndexChanged.connect(self._on_storage_changed)

        self.chk_dry_run = QCheckBox()
        self.chk_force = QCheckBox()
        self.lbl_ftp_mandatory = QLabel()
        self.lbl_ftp_mandatory.setStyleSheet("color: #9e917b; font-size: 11px;")
        self.lbl_ftp_mandatory.setWordWrap(True)

        ftp_grid.addWidget(self.lbl_host, 0, 0)
        ftp_grid.addWidget(self.txt_host, 0, 1)
        ftp_grid.addWidget(self.lbl_port, 0, 2)
        ftp_grid.addWidget(self.spn_port, 0, 3)
        ftp_grid.addWidget(self.btn_detect_storage, 0, 4)
        ftp_grid.addWidget(self.lbl_storage, 1, 0)
        ftp_grid.addWidget(self.cmb_storage, 1, 1, 1, 4)
        ftp_grid.addWidget(self.chk_dry_run, 2, 0, 1, 2)
        ftp_grid.addWidget(self.chk_force, 2, 2, 1, 3)
        ftp_grid.addWidget(self.lbl_ftp_mandatory, 3, 0, 1, 5)
        root.addWidget(self.grp_ftp)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_check = QPushButton()
        self.btn_build = QPushButton()
        self.btn_build.setObjectName("primaryBtn")
        self.btn_prompts = QPushButton()
        self.btn_ffpkg = QPushButton()
        self.btn_deploy = QPushButton()
        self.btn_deploy.setObjectName("primaryBtn")

        self.btn_check.setIcon(_make_ps_button_icon("square"))
        self.btn_build.setIcon(_make_ps_button_icon("triangle"))
        self.btn_prompts.setIcon(_make_ps_button_icon("circle"))
        self.btn_ffpkg.setIcon(_make_ps_button_icon("square"))
        self.btn_deploy.setIcon(_make_ps_button_icon("cross"))

        self.btn_check.clicked.connect(self._run_check)
        self.btn_build.clicked.connect(self._run_build)
        self.btn_prompts.clicked.connect(self._run_prompts)
        self.btn_ffpkg.clicked.connect(self._run_ffpkg)
        self.btn_deploy.clicked.connect(self._run_deploy)

        for btn in (self.btn_check, self.btn_build, self.btn_prompts, self.btn_ffpkg, self.btn_deploy):
            btn.setIconSize(QSize(20, 20))
            btn_row.addWidget(btn)
        outer_lay.addLayout(btn_row)

        self.grp_log = QGroupBox()
        log_layout = QVBoxLayout(self.grp_log)
        log_layout.setContentsMargins(8, 6, 8, 6)
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setMinimumHeight(92)
        self.txt_log.setMaximumHeight(160)
        log_layout.addWidget(self.txt_log)
        outer_lay.addWidget(self.grp_log, 1)

    def _on_lang_changed(self) -> None:
        code = self.cmb_lang.currentData()
        if code in UI_STRINGS:
            self.set_language(code)

    def set_language(self, lang: str) -> None:
        self._lang = lang if lang in UI_STRINGS else "en"
        want_idx = 0 if self._lang == "en" else 1
        if self.cmb_lang.currentIndex() != want_idx:
            self.cmb_lang.blockSignals(True)
            self.cmb_lang.setCurrentIndex(want_idx)
            self.cmb_lang.blockSignals(False)
        t = UI_STRINGS[self._lang]
        self.setWindowTitle(t["title"])
        self.lbl_banner_title.setText(t["banner_title"])
        self.lbl_subtitle.setText(t["subtitle"])
        self.lbl_badge.setText(t["badge"])
        self.lbl_lang.setText(t["lang_label"])
        self.tabs.setTabText(0, t["tab_main"])
        self.tabs.setTabText(1, t["tab_art"])
        self.grp_paths.setTitle(t["grp_paths"])
        self.lbl_game_dir.setText(t["game_dir"])
        self.txt_game_dir.setPlaceholderText(t["game_placeholder"])
        self.btn_browse_game.setText(t["browse_folder"])
        self.btn_browse_game_file.setText(t["browse_file"])
        self.lbl_keys_file.setText(t["keys_file"])
        self.txt_keys_file.setPlaceholderText(t["keys_placeholder"])
        self.btn_browse_keys.setText(t["browse"])
        self.lbl_title_dir.setText(t["title_dir"])
        self.btn_browse_title.setText(t["browse"])
        self.grp_cfg.setTitle(t["grp_cfg"])
        self.lbl_res.setText(t["res"])
        self.lbl_hz.setText(t["hz"])
        self.lbl_fg.setText(t["fg"])
        self.cmb_fg.setItemText(0, t["fg_fsr3"])
        self.cmb_fg.setItemText(1, t["fg_off"])
        self.cmb_fg.setToolTip(t["fg_tooltip"])
        self.lbl_prompts_layout.setText(t["prompts_layout"])
        self.cmb_prompts_layout.setItemText(0, t["prompt_western"])
        self.cmb_prompts_layout.setItemText(1, t["prompt_nintendo"])
        self.cmb_prompts_layout.setToolTip(t["prompts_tooltip"])
        self.grp_art.setTitle(t["grp_art"])
        self.lbl_cover_img.setText(t["cover_img"])
        self.btn_browse_cover.setText(t["browse"])
        self.lbl_logo_img.setText(t["logo_img"])
        self.btn_browse_logo.setText(t["browse"])
        self.lbl_art_auto.setText(t["art_auto_note"])
        self.btn_artwork.setText(t["btn_artwork"])
        title_root, data_root = storage_paths(self._current_storage_root())
        self.grp_ftp.setTitle(t["grp_ftp"].format(data_root=data_root))
        self.lbl_host.setText(t["host"])
        self.lbl_port.setText(t["port"])
        self.btn_detect_storage.setText(t["detect_storage"])
        self.lbl_storage.setText(t["storage"])
        cur_storage_idx = self.cmb_storage.currentIndex()
        for i, (_, (lbl_es, lbl_en)) in enumerate(STORAGE_LABELS.items()):
            self.cmb_storage.setItemText(i, lbl_es if self._lang == "es" else lbl_en)
        if cur_storage_idx >= 0:
            self.cmb_storage.setCurrentIndex(cur_storage_idx)
        self.chk_dry_run.setText(t["dry_run"])
        self.chk_force.setText(t["force"])
        self.lbl_ftp_mandatory.setText(
            t["ftp_mandatory_note"].format(title_root=title_root, data_root=data_root)
        )
        self.btn_check.setText(t["btn_check"])
        self.btn_build.setText(t["btn_build"])
        self.btn_prompts.setText(t["btn_prompts"])
        self.btn_ffpkg.setText(t["btn_ffpkg"])
        self.btn_deploy.setText(t["btn_deploy"])
        self.grp_log.setTitle(t["grp_log"])

    def _append_log(self, text: str) -> None:
        self.txt_log.appendPlainText(text)

    def _set_busy(self, busy: bool) -> None:
        for btn in (self.btn_check, self.btn_build, self.btn_prompts, self.btn_ffpkg, self.btn_artwork, self.btn_deploy):
            btn.setEnabled(not busy)
        if hasattr(self, "tabs"):
            self.tabs.setEnabled(not busy)
        if hasattr(self, "lang_combo"):
            self.lang_combo.setEnabled(not busy)

    def _start_worker(self, task: Callable[[Callable[[str], None]], str]) -> None:
        t = UI_STRINGS[self._lang]
        if self._worker is not None and self._worker.isRunning():
            self._append_log(t["busy"])
            return
        self._set_busy(True)
        worker = _BuilderWorker(task)
        worker.log_line.connect(self._append_log)
        worker.finished_ok.connect(self._on_worker_ok)
        worker.finished_err.connect(self._on_worker_err)
        self._worker = worker
        worker.start()

    def _on_worker_ok(self, msg: str) -> None:
        self._set_busy(False)
        self._append_log(f"[OK] {msg or UI_STRINGS[self._lang]['done']}")

    def _on_worker_err(self, err: str) -> None:
        self._set_busy(False)
        self._append_log(f"[ERR] {UI_STRINGS[self._lang]['failed']} {err}")

    def _browse_game_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, UI_STRINGS[self._lang]["game_dir"])
        if chosen:
            self.txt_game_dir.setText(chosen)

    def _browse_game_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            UI_STRINGS[self._lang]["game_dir"],
            "",
            "Game Dumps & Archives (*.nup *.nx *.xci *.nsp *.zip *.7z *.tar *.tar.gz *.tgz *.tar.xz *.tar.bz2);;All Files (*)",
        )
        if chosen:
            self.txt_game_dir.setText(chosen)

    def _browse_keys_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            UI_STRINGS[self._lang]["keys_file"],
            "",
            "Keys (*.keys);;All Files (*)",
        )
        if chosen:
            self.txt_keys_file.setText(chosen)

    def _browse_title_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, UI_STRINGS[self._lang]["title_dir"])
        if chosen:
            self.txt_title_dir.setText(chosen)

    def _browse_cover_img(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            UI_STRINGS[self._lang]["cover_img"],
            "",
            "Images (*.png *.jpg *.jpeg *.webp);;All Files (*)",
        )
        if chosen:
            self.txt_cover_img.setText(chosen)

    def _browse_logo_img(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            UI_STRINGS[self._lang]["logo_img"],
            "",
            "Images (*.png *.webp);;All Files (*)",
        )
        if chosen:
            self.txt_logo_img.setText(chosen)

    def _current_artwork_options(self) -> ArtworkOptions | None:
        cover_txt = self.txt_cover_img.text().strip()
        logo_txt = self.txt_logo_img.text().strip()
        if not cover_txt and not logo_txt:
            return None
        return ArtworkOptions(
            cover_image=Path(cover_txt) if cover_txt else None,
            logo_image=Path(logo_txt) if logo_txt else None,
        )

    def _current_keys_path(self) -> Path | None:
        txt = self.txt_keys_file.text().strip()
        return Path(txt) if txt else None

    def _current_storage_root(self) -> str:
        return normalize_storage_root(str(self.cmb_storage.currentData() or "/data"))

    def _on_storage_changed(self) -> None:
        t = UI_STRINGS[self._lang]
        title_root, data_root = storage_paths(self._current_storage_root())
        self.grp_ftp.setTitle(t["grp_ftp"].format(data_root=data_root))
        self.lbl_ftp_mandatory.setText(
            t["ftp_mandatory_note"].format(title_root=title_root, data_root=data_root)
        )

    def _open_connect_dialog(self) -> None:
        dlg = _ConnectPs5Dialog(
            self,
            lang=self._lang,
            initial_host=self.txt_host.text().strip(),
            initial_port=int(self.spn_port.value()),
            initial_storage=self._current_storage_root(),
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            if dlg.selected_host:
                self.txt_host.setText(dlg.selected_host)
            self.spn_port.setValue(dlg.selected_port)
            idx = self.cmb_storage.findData(dlg.selected_storage)
            if idx >= 0:
                self.cmb_storage.setCurrentIndex(idx)
            self._on_storage_changed()

    def _run_artwork(self) -> None:
        title_dir = Path(self.txt_title_dir.text().strip() or str(default_title_dir()))
        opts = self._current_artwork_options()

        def _task(log: Callable[[str], None]) -> str:
            out_dir = title_dir / "sce_sys"
            written = generate_port_artwork(out_dir, options=opts)
            log(f"Generated PS5 PNG artwork in {out_dir}: {', '.join(sorted(written.keys()))}")
            log("Encoding 4K DX10 BC7_UNORM DDS covers (pic0.dds, pic1.dds) for PS5 Home Screen...")
            dds_written = generate_ps5_home_dds(out_dir, options=opts)
            log(f"Generated 4K BC7 DDS covers: {', '.join(sorted(dds_written.keys()))}")
            return str(out_dir)

        self._start_worker(_task)

    def _run_check(self) -> None:
        lang = self._lang

        def _task(log: Callable[[str], None]) -> str:
            report, _ = format_check_report(collect_readiness(), lang=lang)
            for line in report.splitlines():
                log(line)
            return UI_STRINGS[lang]["done"]

        self._start_worker(_task)

    def _resolve_aux_dirs(self, title_dir: Path, prompts_layout: str) -> tuple[Path, Path]:
        custom = title_dir.resolve() != default_title_dir().resolve()
        prompts_name = prompts_dir_name_for_layout(prompts_layout)
        local_prompts = title_dir / prompts_name
        local_shaders = title_dir / "shader-cache"
        prompts_dir = local_prompts if (custom or local_prompts.is_dir()) else default_cli_prompts_dir(prompts_layout)
        shaders_dir = local_shaders if (custom or (local_shaders / "shader-cache.pack").is_file()) else default_shaders_dir()
        return prompts_dir, shaders_dir

    def _run_build(self) -> None:
        t = UI_STRINGS[self._lang]
        game_text = self.txt_game_dir.text().strip()
        if not game_text or not Path(game_text).expanduser().exists():
            self._append_log(f"[ERR] {t['need_game']}")
            return

        game_source = Path(game_text).expanduser()
        title_dir = Path(self.txt_title_dir.text().strip() or str(default_title_dir()))
        keys_path = self._current_keys_path()
        res = self.cmb_res.currentText()
        hz = int(self.cmb_hz.currentText())
        fg = str(self.cmb_fg.currentData() or "fsr3")
        storage_root = self._current_storage_root()
        prompts_layout = str(self.cmb_prompts_layout.currentData() or "western")
        prompts_dir, shaders_dir = self._resolve_aux_dirs(title_dir, prompts_layout)
        artwork_opts = self._current_artwork_options()

        def _task(log: Callable[[str], None]) -> str:
            log(f"Building {TITLE_ID} ({res} @ {hz}Hz, frame_gen={fg}, storage={storage_root}) from {game_source.name}...")
            eboot = run_build_pipeline(
                game_dir=game_source,
                title_dir=title_dir,
                res=res,
                hz=hz,
                frame_gen=fg,
                storage_root=storage_root,
                include_prompts=True,
                prompts_layout=prompts_layout,
                prompts_dir=prompts_dir,
                include_shaders=True,
                shaders_dir=shaders_dir,
                artwork_options=artwork_opts,
                keys_path=keys_path,
                log_cb=log,
            )
            return str(eboot)

        self._start_worker(_task)

    def _run_prompts(self) -> None:
        t = UI_STRINGS[self._lang]
        game_text = self.txt_game_dir.text().strip()
        if not game_text or not Path(game_text).expanduser().exists():
            self._append_log(f"[ERR] {t['need_game']}")
            return
        game_source = Path(game_text).expanduser()
        title_dir = Path(self.txt_title_dir.text().strip() or str(default_title_dir()))
        custom = title_dir.resolve() != default_title_dir().resolve()
        work_cwd = (title_dir / ".work") if custom else writable_work_root()
        work_cwd.mkdir(parents=True, exist_ok=True)
        keys_path = self._current_keys_path()
        layout = str(self.cmb_prompts_layout.currentData() or "western")
        out_dir, _ = self._resolve_aux_dirs(title_dir, layout)

        def _task(log: Callable[[str], None]) -> str:
            upstream_root = resolve_upstream_root()
            effective = game_source
            if effective.is_file() or not (effective / "exefs").is_dir():
                effective = resolve_game_source(
                    effective,
                    work_dir=(work_cwd / "extracted-dumps") if custom else (title_dir.parent / "extracted-dumps"),
                    upstream_root=upstream_root,
                    keys_path=keys_path,
                    log_cb=log,
                )
            env = os.environ.copy()
            env[f"{ENV_PREFIX}_PS5_SDK_SRC"] = str(resolve_sdk_dir())
            env[f"{ENV_PREFIX}_UPSTREAM_SRC"] = str(upstream_root)
            if custom:
                env[f"{ENV_PREFIX}_WORK_ROOT"] = str(work_cwd)
                env["PORT_WORK_ROOT"] = str(work_cwd)
            prompts_script = PROJECT_ROOT / "scripts" / "eow_ps_prompts.py"
            if not prompts_script.is_file():
                prompts_script = PROJECT_ROOT / "scripts" / "ps_prompts.py"
            cmd = [
                sys.executable,
                str(prompts_script),
                "--romfs-dir",
                str(effective),
                "--out-dir",
                str(out_dir),
                "--layout",
                layout,
            ]
            _run_logged(cmd, cwd=work_cwd, env=env, log_cb=log)
            return str(out_dir)

        self._start_worker(_task)

    def _run_ffpkg(self) -> None:
        t = UI_STRINGS[self._lang]
        game_text = self.txt_game_dir.text().strip()
        if not game_text or not Path(game_text).expanduser().exists():
            self._append_log(f"[ERR] {t['need_game']}")
            return
        game_source = Path(game_text).expanduser()
        title_dir = Path(self.txt_title_dir.text().strip() or str(default_title_dir()))
        custom = title_dir.resolve() != default_title_dir().resolve()
        work_cwd = (title_dir / ".work") if custom else writable_work_root()
        work_cwd.mkdir(parents=True, exist_ok=True)
        keys_path = self._current_keys_path()
        layout = str(self.cmb_prompts_layout.currentData() or "western")
        prompts_dir, shaders_dir = self._resolve_aux_dirs(title_dir, layout)

        def _task(log: Callable[[str], None]) -> str:
            effective = game_source
            if effective.is_file() or not (effective / "exefs").is_dir():
                effective = resolve_game_source(
                    effective,
                    work_dir=(work_cwd / "extracted-dumps") if custom else (title_dir.parent / "extracted-dumps"),
                    upstream_root=resolve_upstream_root(),
                    keys_path=keys_path,
                    log_cb=log,
                )
            out_ffpkg = build_ffpkg(
                title_dir,
                game_dir=effective,
                shader_cache_dir=shaders_dir,
                prompts_dir=prompts_dir,
                progress_cb=log,
            )
            return str(out_ffpkg)

        self._start_worker(_task)

    def _run_deploy(self) -> None:
        t = UI_STRINGS[self._lang]
        host = self.txt_host.text().strip()
        dry_run = self.chk_dry_run.isChecked()
        if not dry_run and not host:
            self._append_log(f"[ERR] {t['need_host']}")
            return

        port = int(self.spn_port.value())
        title_dir = Path(self.txt_title_dir.text().strip() or str(default_title_dir()))
        force = self.chk_force.isChecked()
        storage_root = self._current_storage_root()
        prompts_layout = str(self.cmb_prompts_layout.currentData() or "western")
        prompts_dir, shaders_dir = self._resolve_aux_dirs(title_dir, prompts_layout)

        def _task(log: Callable[[str], None]) -> str:
            res = deploy_full_title(
                host=host,
                port=port,
                title_dir=title_dir,
                storage_root=storage_root,
                prompts_dir=prompts_dir,
                prompts_layout=prompts_layout,
                shader_cache_dir=shaders_dir,
                include_shaders=True,
                include_prompts=True,
                include_game=True,
                force=force,
                dry_run=dry_run,
                progress_cb=log,
            )
            return f"uploaded={len(res.uploaded)}, skipped={len(res.skipped)}, dry_run={res.dry_run}"

        self._start_worker(_task)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"Launch {APP_NAME} PyQt6 desktop GUI.")
    parser.add_argument("--lang", choices=("en", "es"), default="en", help="Initial GUI language (en|es).")
    args = parser.parse_args(argv)

    try:
        _, qt_widgets = _import_pyqt6()
    except ImportError:
        print(UI_STRINGS[args.lang]["missing_pyqt6"], file=sys.stderr)
        return 1

    app = qt_widgets.QApplication.instance() or qt_widgets.QApplication(sys.argv[:1])
    win = PS5PortBuilderWindow(lang=args.lang)
    win.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
