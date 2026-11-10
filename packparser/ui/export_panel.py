"""Bottom dock: choose readable data groups, frames and destination."""

from __future__ import annotations

from pathlib import Path
from datetime import datetime

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import export as exporter
from ..pack import Pack
from ..paths import default_export_root
from .widgets import CollapsibleBox


class ExportWorker(QThread):
    progress = Signal(int, int)   # done, total
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, pack: Pack, out_dir: str, channels: list[str],
                 frames: list[int], mf4=None, offset: float = 0.0,
                 sync: dict | None = None, label: str = "",
                 context: dict | None = None, parent=None):
        super().__init__(parent)
        self.pack = pack
        self.out_dir = out_dir
        self.channels = channels
        self.frames = frames
        self.mf4 = mf4
        self.offset = float(offset or 0.0)
        self.sync = sync
        self.label = label
        self.context = context or {}

    def run(self) -> None:
        try:
            manifest = exporter.export(
                self.pack,
                Path(self.out_dir),
                self.channels,
                self.frames,
                mf4=self.mf4,
                offset=self.offset,
                progress=lambda done, total: self.progress.emit(done, total),
                cancelled=self.isInterruptionRequested,
                sync=self.sync,
                label=self.label,
                context=self.context,
            )
            self.done.emit(manifest)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class ExportPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.pack: Pack | None = None
        self.mf4 = None
        self.offset = 0.0
        self.sync: dict | None = None
        self.current_frame = 0
        self._progress_state = {"done": 0, "total": 0}
        self._last_manifest: dict | None = None
        self._last_error = ""
        self.worker: ExportWorker | None = None
        self._last_dir: str | None = None
        self._applying_preset = False
        self._estimate_cache: dict[tuple, dict] = {}
        self._last_size_warning = ""
        self._estimate_timer = QTimer(self)
        self._estimate_timer.setSingleShot(True)
        self._estimate_timer.timeout.connect(lambda: self._update_hint(False))

        title = QLabel("Save data")
        title.setObjectName("sectionTitle")
        self.dest_root = default_export_root()
        self.dest_label = QLabel(f"Location: {self.dest_root}")
        self.dest_label.setObjectName("muted")
        self.dest_label.setWordWrap(True)
        self.size_hint = QLabel("")
        self.size_hint.setObjectName("muted")
        self.size_hint.setWordWrap(True)

        # -- what to save --------------------------------------------------
        self.checks: dict[str, QCheckBox] = {}
        pack_specs = [
            ("camera", "Camera images (JPEG)", True,
             "One .jpg per selected frame"),
            ("messages", "Decoded messages (JSON)", True,
             "Complete protobuf field tree per frame"),
            ("objects", "Objects (CSV)", True,
             "Every valid box with id, class, size, pose and pixel rect"),
            ("lanes", "Lanes (CSV)", True,
             "Lane boundaries with side, confidence and sampled points"),
            ("ego", "Ego / odometry (CSV)", True,
             "Signed speed, magnitude, gear, yaw, acceleration and position"),
            ("channels", "Decoded channels (JSON)", True,
             "All named pack channels decoded per frame"),
            ("events", "Pack events (CSV)", True,
             "AEB / FCW / LDW state for every selected frame"),
            ("plots", "Plot timeline (CSV)", True,
             "Speed, object/lane counts and event flags for plotting"),
            ("synced", "Synced timeline (CSV)", True,
             "Pack and MF4 values per frame on both clocks plus wall-clock time"),
            ("summary", "Recording summary (JSON + Markdown)", True,
             "Validity checks, data-quality warnings, sync evidence and events"),
            ("mdf", "Pack signals as MF4 (asammdf)", False,
             "Decoded pack signals in an MF4 file on the MF4 time base"),
            ("raw", "Raw blocks (BIN)", False,
             "Opaque per-frame block, useful for low-level inspection"),
        ]
        mf4_specs = [
            ("mf4_signals", "MF4 signals (CSV)", False,
             "Long format: frame, time, signal, value for every MF4 channel"),
            ("mf4_geometry", "MF4 objects + lanes (CSV)", False,
             "Fusion object geometry and lane boundaries at frame times"),
            ("mf4_events", "MF4 event windows (CSV)", False,
             "Detected AEB / FCW / LDW windows with source and duration"),
        ]

        pack_grid = QGridLayout()
        pack_grid.setHorizontalSpacing(12)
        pack_grid.setVerticalSpacing(5)
        for i, (key, label, checked, tip) in enumerate(pack_specs):
            check = QCheckBox(label)
            check.setChecked(checked)
            check.setToolTip(tip)
            check.toggled.connect(self._channel_toggled)
            self.checks[key] = check
            pack_grid.addWidget(check, i, 0)
        pack_grid.setColumnStretch(0, 1)

        mf4_grid = QGridLayout()
        mf4_grid.setHorizontalSpacing(12)
        mf4_grid.setVerticalSpacing(5)
        for i, (key, label, checked, tip) in enumerate(mf4_specs):
            check = QCheckBox(label)
            check.setChecked(checked)
            check.setEnabled(False)
            check.setToolTip(tip)
            check.toggled.connect(self._channel_toggled)
            self.checks[key] = check
            mf4_grid.addWidget(check, i, 0)
        mf4_grid.setColumnStretch(0, 1)

        step1_box = CollapsibleBox("Data to save", expanded=True)
        self.step1_box = step1_box
        step1 = step1_box.body_layout
        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)
        preset_label = QLabel("Preset")
        preset_label.setObjectName("fieldLabel")
        preset_row.addWidget(preset_label)
        self.preset_combo = QComboBox()
        self.preset_combo.setToolTip(
            "One click picks a sensible group set. Any manual tick switches "
            "back to Custom selection."
        )
        for entry in exporter.EXPORT_PRESETS:
            self.preset_combo.addItem(entry["label"], entry["id"])
        self.preset_combo.currentIndexChanged.connect(self._preset_changed)
        preset_row.addWidget(self.preset_combo, 1)
        step1.addLayout(preset_row)
        self.preset_note = QLabel("")
        self.preset_note.setObjectName("muted")
        self.preset_note.setWordWrap(True)
        step1.addWidget(self.preset_note)
        step1.addWidget(self._group_label("Pack data"))
        step1.addLayout(pack_grid)
        step1.addWidget(self._group_label("MF4 measurement"))
        step1.addLayout(mf4_grid)
        self.mf4_hint = QLabel("No MF4 loaded — MF4 groups are disabled.")
        self.mf4_hint.setObjectName("muted")
        self.mf4_hint.setWordWrap(True)
        step1.addWidget(self.mf4_hint)

        # -- which frames --------------------------------------------------
        self.rb_all = QRadioButton("All frames")
        self.rb_all.setChecked(True)
        self.rb_all.setToolTip("Export every frame in the recording")
        self.rb_current = QRadioButton("Current frame only")
        self.rb_current.setToolTip("Export only the frame shown in the viewer")
        self.rb_range = QRadioButton("Frame range")
        self.rb_range.setToolTip("Export the inclusive range below")
        self.spin_from = QSpinBox()
        self.spin_to = QSpinBox()
        for spin in (self.spin_from, self.spin_to):
            spin.setRange(0, 0)
            spin.setMinimumWidth(92)
            spin.setToolTip("First and last frame of the range to export")
        range_row = QHBoxLayout()
        range_row.setSpacing(8)
        range_row.addWidget(QLabel("From"))
        range_row.addWidget(self.spin_from)
        range_row.addSpacing(6)
        range_row.addWidget(QLabel("To"))
        range_row.addWidget(self.spin_to)
        range_row.addStretch(1)

        step2_box = CollapsibleBox("Frames to save", expanded=True)
        self.step2_box = step2_box
        step2 = step2_box.body_layout
        step2.addWidget(self.rb_all)
        step2.addWidget(self.rb_current)
        step2.addWidget(self.rb_range)
        step2.addLayout(range_row)
        step2.addStretch(1)

        # -- name ------------------------------------------------------------
        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("Optional label, e.g. CCRS 40 km/h run 3")
        self.label_edit.setToolTip(
            "Added to the folder name and the README so saved runs are easy to find"
        )
        self.label_edit.setMaxLength(60)
        step3_box = CollapsibleBox("Folder name", expanded=True)
        self.step3_box = step3_box
        step3_box.body_layout.addWidget(self.label_edit)
        self.folder_preview = QLabel("")
        self.folder_preview.setObjectName("muted")
        self.folder_preview.setWordWrap(True)
        step3_box.body_layout.addWidget(self.folder_preview)
        self.label_edit.textChanged.connect(self._update_folder_preview)

        for widget in (self.rb_all, self.rb_current, self.rb_range):
            widget.toggled.connect(self._update_hint)
        self.spin_from.valueChanged.connect(self._update_hint)
        self.spin_to.valueChanged.connect(self._update_hint)

        # The Workbench is a narrow right-side dock, so the two decisions stack
        # vertically: first which data to save, then which frames to save.
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(7)
        body_lay.addWidget(step1_box)
        body_lay.addWidget(step2_box)
        body_lay.addWidget(step3_box)
        body_lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        # -- actions -------------------------------------------------------
        self.btn_export = QPushButton("Save")
        self.btn_export.setObjectName("primary")
        self.btn_export.setMinimumWidth(96)
        self.btn_export.setToolTip("Write every ticked group into a new timestamped folder")
        self.btn_export.clicked.connect(self.choose_and_export)
        self.btn_dest = QPushButton("Location…")
        self.btn_dest.setToolTip("Pick a different parent folder for future saves")
        self.btn_dest.clicked.connect(self._pick_root)
        self.btn_open = QPushButton("Open folder")
        self.btn_open.setEnabled(False)
        self.btn_open.setToolTip("Open the folder that received the last export")
        self.btn_open.clicked.connect(self._open_folder)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setToolTip("Stop the running export after the current file")
        self.btn_cancel.clicked.connect(self._cancel)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setMinimumWidth(0)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.status.setMinimumWidth(0)

        actions = QGridLayout()
        actions.setHorizontalSpacing(8)
        actions.setVerticalSpacing(8)
        actions.addWidget(self.btn_export, 0, 0)
        actions.addWidget(self.btn_cancel, 0, 1)
        actions.addWidget(self.btn_dest, 1, 0)
        actions.addWidget(self.btn_open, 1, 1)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 10)
        outer.setSpacing(8)
        outer.addWidget(title)
        outer.addWidget(self.dest_label)
        outer.addWidget(self.size_hint)
        outer.addWidget(scroll, 1)
        outer.addLayout(actions)
        outer.addWidget(self.progress)
        outer.addWidget(self.status)
        self._preset_changed()

    @staticmethod
    def _group_label(text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setObjectName("groupLabel")
        return label

    def _update_folder_preview(self, *_args) -> None:
        if self.pack is None:
            self.folder_preview.setText("")
            return
        name = self._folder_name(self.label_edit.text(), "<date>_<time>")
        self.folder_preview.setText(f"{Path(self.dest_root) / name}")

    def _folder_name(self, label: str, stamp: str) -> str:
        def clean(text: str) -> str:
            return "".join(
                char if char.isalnum() or char in "-_." else "_" for char in text
            ).strip("_")

        name = clean(Path(self.pack.path).stem) or "pack" if self.pack else "pack"
        extra = clean(label.strip().replace(" ", "-"))
        return f"{name}_{extra}_{stamp}" if extra else f"{name}_{stamp}"

    # -- api ---------------------------------------------------------------

    def set_pack(self, pack: Pack) -> None:
        self.pack = pack
        self._estimate_cache.clear()
        last = max(0, len(pack.frames) - 1)
        self.spin_from.setRange(0, last)
        self.spin_to.setRange(0, last)
        self.spin_to.setValue(last)
        self.spin_from.setValue(0)
        self.btn_export.setEnabled(True)
        self.status.setText("")
        self._update_folder_preview()
        self._update_hint()

    def set_sync(self, sync: dict | None) -> None:
        """Synchronisation evidence written into every manifest and README."""
        self.sync = dict(sync) if sync else None

    def set_context(self, mf4, offset: float, sync: dict | None = None) -> None:
        self.mf4 = mf4
        self.offset = float(offset or 0.0)
        if sync is not None:
            self.set_sync(sync)
        elif mf4 is None:
            self.sync = None
        self._estimate_cache.clear()
        enabled = mf4 is not None
        for key in ("mf4_signals", "mf4_geometry", "mf4_events"):
            check = self.checks.get(key)
            if check is not None:
                check.setEnabled(enabled)
                if not enabled:
                    check.setChecked(False)
        self.mf4_hint.setText(
            f"MF4 attached: {Path(mf4.path).name} — {len(mf4.signal_names()):,} channels."
            if enabled else "No MF4 loaded — MF4 groups are disabled."
        )
        if self.preset_combo.currentData() != "custom":
            self._preset_changed()
        else:
            self._update_hint()

    def set_current_frame(self, index: int) -> None:
        self.current_frame = index

    # -- selection ---------------------------------------------------------

    def selected_channels(self) -> list[str]:
        return [key for key, check in self.checks.items() if check.isChecked()]

    def selected_frames(self) -> list[int]:
        if self.pack is None:
            return []
        n = len(self.pack.frames)
        if self.rb_all.isChecked():
            return list(range(n))
        if self.rb_current.isChecked():
            return [max(0, min(n - 1, self.current_frame))]
        a, b = sorted((self.spin_from.value(), self.spin_to.value()))
        return list(range(a, min(b, n - 1) + 1))

    def _channel_toggled(self, _checked: bool = False) -> None:
        if not self._applying_preset and self.preset_combo.currentData() != "custom":
            self.preset_combo.blockSignals(True)
            self.preset_combo.setCurrentIndex(0)
            self.preset_combo.blockSignals(False)
        self._update_hint()

    def _preset_changed(self, _index: int | None = None) -> None:
        preset = self.preset_combo.currentData() or "custom"
        description = next(
            (entry.get("description", "") for entry in exporter.EXPORT_PRESETS
             if entry["id"] == preset), "",
        )
        self.preset_note.setText(description)
        if preset == "custom":
            return
        wanted = set(exporter.preset_channels(preset))
        self._applying_preset = True
        try:
            for key, check in self.checks.items():
                enabled = check.isEnabled()
                check.setChecked(key in wanted and enabled)
        finally:
            self._applying_preset = False
        self._update_hint()

    def _notify(self, kind: str, title: str, message: str) -> None:
        try:
            notifier = self.window().notifications
        except (AttributeError, RuntimeError):
            return
        notifier.show_message(kind, title, message)

    def _update_hint(self, allow_schedule: bool = True) -> None:
        if self.pack is None:
            return
        channels = self.selected_channels()
        frames = self.selected_frames()
        if not channels:
            self.size_hint.setText("Tick at least one data type to save.")
            return
        names = {
            "camera": "images", "messages": "messages", "objects": "objects",
            "lanes": "lanes", "ego": "odometry", "channels": "decoded channels",
            "events": "pack events", "plots": "plot timeline", "raw": "raw blocks",
            "mf4_signals": "MF4 signals", "mf4_geometry": "MF4 objects/lanes",
            "mf4_events": "MF4 event windows", "synced": "synced timeline",
            "summary": "summary", "mdf": "MF4 file",
        }
        data = " + ".join(names.get(channel, channel) for channel in channels)
        frames_text = "1 frame" if len(frames) == 1 else f"{len(frames)} frames"
        key = (
            tuple(channels),
            frames[0] if frames else None,
            frames[-1] if frames else None,
            len(frames),
            id(self.mf4),
            round(float(self.offset), 6),
        )
        estimate = self._estimate_cache.get(key)
        if estimate is None and allow_schedule and "mf4_signals" in channels:
            # Sampling thousands of MF4 channels takes a couple of seconds;
            # debounce it so typing a frame range stays responsive.
            self.size_hint.setText("Estimating output size…")
            self.size_hint.setStyleSheet("")
            self._estimate_timer.start(300)
            return
        if estimate is None:
            try:
                estimate = exporter.estimate_export_size(
                    self.pack, channels, frames, mf4=self.mf4,
                    offset=self.offset, signal_samples=4,
                )
                self._estimate_cache[key] = estimate
            except Exception:  # noqa: BLE001 - estimate must never block saving
                self.size_hint.setText("Estimated size: unavailable")
                return
        size = int(estimate.get("bytes") or 0)
        if size >= 1024 ** 3:
            size_text = f"{size / 1024 ** 3:.2f} GB"
        elif size >= 1024 ** 2:
            size_text = f"{size / 1024 ** 2:.1f} MB"
        else:
            size_text = f"{size / 1024:.0f} KB"
        warning = bool(estimate.get("warning"))
        text = f"{frames_text} · {data} · about {size_text}"
        if warning:
            self.size_hint.setStyleSheet("color: #e3b341;")
        else:
            self.size_hint.setStyleSheet("")
        self.size_hint.setText(text)
        signature = text if warning else ""
        if signature and signature != self._last_size_warning:
            self._last_size_warning = signature
            self._notify(
                "warning",
                "Large export",
                f"{text}. Narrow the frame range or drop a group if disk "
                "space is limited.",
            )
        elif not signature:
            self._last_size_warning = ""

    # -- export ------------------------------------------------------------

    def _new_folder(self, root=None, label: str | None = None) -> Path | None:
        """Create ``<pack>[_<label>]_<date>_<time>`` under the destination root."""
        if self.pack is None:
            return None
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        base = self._folder_name(
            self.label_edit.text() if label is None else label, stamp
        )
        root = Path(root) if root else Path(self.dest_root)
        try:
            root.mkdir(parents=True, exist_ok=True)
            folder = root / base
            suffix = 1
            while folder.exists():
                suffix += 1
                folder = root / f"{base}_{suffix}"
            folder.mkdir(parents=True)
        except OSError as exc:
            self.status.setText(f"Could not create the save folder: {exc}")
            return None
        return folder

    def _pick_root(self) -> None:
        current = str(self.dest_root)
        folder = QFileDialog.getExistingDirectory(
            self, "Parent folder for saved data", current
        )
        if not folder:
            return
        self.dest_root = Path(folder)
        self.dest_label.setText(f"Location: {self.dest_root}")
        self._update_folder_preview()

    def choose_and_export(self) -> None:
        if self.pack is None or self.worker is not None:
            return
        if not self.selected_channels():
            self.status.setText("Tick at least one data type before saving.")
            return
        if any(key.startswith("mf4_") for key in self.selected_channels()) and self.mf4 is None:
            self.status.setText("Load the MF4 measurement before exporting MF4 groups.")
            return
        folder = self._new_folder()
        if folder is None:
            return
        self._start(str(folder))

    # -- programmatic API (agents) --------------------------------------------

    def start_export(self, channels: list[str], frames: list[int],
                     root=None, label: str = "") -> Path:
        """Start a save without dialogs and return the new folder."""
        if self.pack is None:
            raise ValueError("no pack is open")
        if self.worker is not None:
            raise ValueError("a save is already running; poll export.status")
        if any(key.startswith("mf4_") for key in channels) and self.mf4 is None:
            raise ValueError("MF4 groups need a loaded MF4")
        folder = self._new_folder(root=root, label=label)
        if folder is None:
            raise ValueError(self.status.text() or "could not create the folder")
        self._start(str(folder), channels=list(channels), frames=list(frames), label=label)
        return folder

    def export_status(self) -> dict:
        manifest = self._last_manifest or {}
        return {
            "running": self.worker is not None,
            "progress": dict(self._progress_state),
            "folder": self._last_dir,
            "error": self._last_error or None,
            "written": manifest.get("written"),
            "groups": manifest.get("channels"),
            "label": manifest.get("label"),
        }

    def cancel(self) -> dict:
        self._cancel()
        return self.export_status()

    def _context(self) -> dict:
        from .. import __version__

        return {
            "app": "Pack Parser",
            "app_version": __version__,
            "saved_at_local": datetime.now().astimezone().isoformat(timespec="seconds"),
        }

    def _start(self, folder: str, channels: list[str] | None = None,
               frames: list[int] | None = None, label: str | None = None) -> None:
        frames = self.selected_frames() if frames is None else frames
        channels = self.selected_channels() if channels is None else channels
        label = self.label_edit.text().strip() if label is None else label
        self._last_error = ""
        self._last_dir = folder
        self._progress_state = {"done": 0, "total": len(frames)}
        self.progress.setVisible(True)
        self.progress.setRange(0, max(1, len(frames)))
        self.progress.setValue(0)
        self.btn_export.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.status.setText(f"Saving {len(frames)} frame(s) to {folder}…")
        self.worker = ExportWorker(
            self.pack, folder, channels, frames,
            mf4=self.mf4, offset=self.offset, sync=self.sync, label=label,
            context=self._context(), parent=self,
        )
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(lambda manifest: self._finish(manifest, folder))
        self.worker.failed.connect(self._fail)
        self.worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        self._progress_state = {"done": int(done), "total": int(total)}
        self.progress.setRange(0, max(1, int(total)))
        self.progress.setValue(int(done))

    def _finish(self, manifest: dict, folder: str) -> None:
        self.worker = None
        self._last_manifest = manifest
        self.progress.setVisible(False)
        self.btn_export.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.btn_open.setEnabled(True)
        self._last_dir = folder
        written = manifest.get("written", {})
        message = (
            f"Saved {written.get('files', 0)} files · "
            f"{written.get('bytes', 0) / 1048576:.1f} MB\n{folder}"
        )
        self.status.setText(message)
        self._notify("success", "Export complete", message)

    def _fail(self, message: str) -> None:
        self.worker = None
        self._last_error = message
        self.progress.setVisible(False)
        self.btn_export.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.status.setText("Export failed: " + message)
        self._notify("error", "Export failed", message)

    def _cancel(self) -> None:
        if self.worker is not None:
            self.worker.requestInterruption()
            self.status.setText("Cancelling after the current frame…")

    def _notify(self, kind: str, title: str, message: str) -> None:
        window = self.window()
        notifier = getattr(window, "notifications", None)
        if notifier is not None:
            notifier.show_message(kind, title, message)

    def _open_folder(self) -> None:
        if not self._last_dir:
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(self._last_dir))
