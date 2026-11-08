"""Bottom dock: two-step export (choose data, choose frames, save)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import export as exporter
from ..pack import Pack


class ExportWorker(QThread):
    progress = Signal(int, int)   # done, total
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, pack: Pack, out_dir: str, channels: list[str], frames: list[int], parent=None):
        super().__init__(parent)
        self.pack = pack
        self.out_dir = out_dir
        self.channels = channels
        self.frames = frames

    def run(self) -> None:
        try:
            out = Path(self.out_dir)
            out.mkdir(parents=True, exist_ok=True)
            total = len(self.frames)
            # Reuse the library export one frame at a time so the UI can show
            # progress; the manifest is written by the library afterwards.
            for i, idx in enumerate(self.frames):
                frame = self.pack.frame(idx)
                if "camera" in self.channels and frame.image is not None:
                    d = out / "camera"
                    d.mkdir(exist_ok=True)
                    (d / f"frame_{idx:05d}.jpg").write_bytes(frame.image.payload)
                if "messages" in self.channels and frame.message is not None:
                    d = out / "messages"
                    d.mkdir(exist_ok=True)
                    (d / f"frame_{idx:05d}.json").write_text(
                        self.pack.message_json(idx), encoding="utf-8"
                    )
                if "raw" in self.channels:
                    blob = self.pack.opaque_bytes(idx)
                    if blob:
                        d = out / "raw"
                        d.mkdir(exist_ok=True)
                        (d / f"frame_{idx:05d}.bin").write_bytes(blob)
                self.progress.emit(i + 1, total)
            manifest = exporter.export(self.pack, out, self.channels, self.frames)
            self.done.emit(manifest)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class ExportPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.pack: Pack | None = None
        self.current_frame = 0
        self.worker: ExportWorker | None = None

        title = QLabel("Save data")
        title.setObjectName("sectionTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint = QLabel("Pick what to save, then the frames, then press Save data")
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        self.hint.setMinimumWidth(0)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)

        def step_title(text: str) -> QLabel:
            label = QLabel(text)
            label.setObjectName("stepTitle")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            return label

        # step 1 - data
        self.chk_camera = QCheckBox("Camera images (JPEG)")
        self.chk_camera.setChecked(True)
        self.chk_camera.setToolTip("Write each frame's camera image as a .jpg")
        self.chk_messages = QCheckBox("Decoded messages (JSON)")
        self.chk_messages.setChecked(True)
        self.chk_messages.setToolTip("Write each frame's decoded message tree as JSON")
        self.chk_raw = QCheckBox("Raw blocks (BIN)")
        self.chk_raw.setToolTip("Write the raw protobuf bytes of every frame")
        step1 = QVBoxLayout()
        step1.setSpacing(3)
        step1.addWidget(step_title("1 · What to save"))
        step1.addWidget(self.chk_camera)
        step1.addWidget(self.chk_messages)
        step1.addWidget(self.chk_raw)

        # step 2 - frames
        self.rb_all = QRadioButton("All frames")
        self.rb_all.setChecked(True)
        self.rb_all.setToolTip("Export every frame in the recording")
        self.rb_current = QRadioButton("Current frame")
        self.rb_current.setToolTip("Export only the frame shown in the viewer")
        self.rb_range = QRadioButton("Frame range")
        self.rb_range.setToolTip("Export the inclusive frame range below")
        self.spin_from = QSpinBox()
        self.spin_to = QSpinBox()
        for s in (self.spin_from, self.spin_to):
            s.setRange(0, 0)
            s.setFixedWidth(80)
            s.setToolTip("First and last frame of the range to export")
        range_row = QHBoxLayout()
        range_row.setSpacing(4)
        range_row.addStretch(1)
        range_row.addWidget(self.spin_from)
        range_row.addWidget(QLabel("to"))
        range_row.addWidget(self.spin_to)
        range_row.addStretch(1)
        step2 = QVBoxLayout()
        step2.setSpacing(3)
        step2.addWidget(step_title("2 · Which frames"))
        step2.addWidget(self.rb_all)
        step2.addWidget(self.rb_current)
        step2.addWidget(self.rb_range)
        step2.addLayout(range_row)

        for w in (self.chk_camera, self.chk_messages, self.chk_raw,
                  self.rb_all, self.rb_current, self.rb_range):
            w.toggled.connect(self._update_hint)
        self.spin_from.valueChanged.connect(self._update_hint)
        self.spin_to.valueChanged.connect(self._update_hint)

        # step 3 - save
        self.btn_export = QPushButton("Save data…")
        self.btn_export.setObjectName("primary")
        self.btn_export.setToolTip(
            "Choose a destination folder and write the selected data"
        )
        self.btn_export.clicked.connect(self.choose_and_export)
        self.btn_open = QPushButton("Open folder")
        self.btn_open.setEnabled(False)
        self.btn_open.setToolTip("Open the folder that received the last export")
        self.btn_open.clicked.connect(self._open_folder)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setToolTip("Stop the running export")
        self.btn_cancel.clicked.connect(self._cancel)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.status.setMinimumWidth(0)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch(1)
        actions.addWidget(self.btn_export)
        actions.addWidget(self.btn_open)
        actions.addWidget(self.btn_cancel)
        actions.addStretch(1)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress.setMaximumWidth(520)

        grid = QGridLayout()
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setHorizontalSpacing(32)

        def step_box(step: QVBoxLayout) -> QWidget:
            holder = QWidget()
            holder.setObjectName("stepHolder")
            holder.setLayout(step)
            return holder

        grid.addWidget(title, 0, 0, 1, 2)
        grid.addWidget(self.hint, 1, 0, 1, 2)
        for column, step in enumerate((step1, step2)):
            grid.addWidget(
                step_box(step),
                2,
                column,
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter,
            )
        grid.addLayout(actions, 3, 0, 1, 2)
        grid.addWidget(
            self.progress, 4, 0, 1, 2, Qt.AlignmentFlag.AlignHCenter
        )
        grid.addWidget(self.status, 5, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.setLayout(grid)
        self._last_dir: str | None = None

    # -- api ---------------------------------------------------------------

    def set_pack(self, pack: Pack) -> None:
        self.pack = pack
        last = max(0, len(pack.frames) - 1)
        self.spin_from.setRange(0, last)
        self.spin_to.setRange(0, last)
        self.spin_to.setValue(last)
        self.spin_from.setValue(0)
        self.btn_export.setEnabled(True)
        self.status.setText("")
        self._update_hint()

    def set_current_frame(self, index: int) -> None:
        self.current_frame = index

    # -- selection ---------------------------------------------------------

    def selected_channels(self) -> list[str]:
        out = []
        if self.chk_camera.isChecked():
            out.append("camera")
        if self.chk_messages.isChecked():
            out.append("messages")
        if self.chk_raw.isChecked():
            out.append("raw")
        return out

    def selected_frames(self) -> list[int]:
        if self.pack is None:
            return []
        n = len(self.pack.frames)
        if self.rb_all.isChecked():
            return list(range(n))
        if self.rb_current.isChecked():
            return [self.current_frame]
        a, b = sorted((self.spin_from.value(), self.spin_to.value()))
        return list(range(a, min(b, n - 1) + 1))

    def _update_hint(self) -> None:
        if self.pack is None:
            return
        channels = self.selected_channels()
        frames = self.selected_frames()
        if not channels:
            self.hint.setText("Tick at least one data type to save")
            return
        names = {"camera": "images", "messages": "messages", "raw": "raw blocks"}
        data = " + ".join(names[channel] for channel in channels)
        frames_text = "1 frame" if len(frames) == 1 else f"{len(frames)} frames"
        self.hint.setText(f"{frames_text} · {data}")

    # -- export ------------------------------------------------------------

    def choose_and_export(self) -> None:
        if self.pack is None or self.worker is not None:
            return
        if not self.selected_channels():
            self.status.setText("Tick at least one data type before saving")
            return
        start = str(Path(self._last_dir) if self._last_dir else Path(self.pack.path).parent)
        folder = QFileDialog.getExistingDirectory(self, "Export to folder", start)
        if not folder:
            return
        self._last_dir = folder
        self._start(folder)

    def _start(self, folder: str) -> None:
        frames = self.selected_frames()
        self.progress.setVisible(True)
        self.progress.setRange(0, max(1, len(frames)))
        self.progress.setValue(0)
        self.btn_export.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.status.setText("Saving…")
        self.worker = ExportWorker(self.pack, folder, self.selected_channels(), frames, self)
        self.worker.progress.connect(lambda d, t: self.progress.setValue(d))
        self.worker.done.connect(lambda m: self._finish(m, folder))
        self.worker.failed.connect(self._fail)
        self.worker.start()

    def _finish(self, manifest: dict, folder: str) -> None:
        self.worker = None
        self.progress.setVisible(False)
        self.btn_export.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.btn_open.setEnabled(True)
        self._last_dir = folder
        w = manifest.get("written", {})
        self.status.setText(
            f"Saved {w.get('files', 0)} files · {w.get('bytes', 0) / 1048576:.1f} MB\n{folder}"
        )

    def _fail(self, message: str) -> None:
        self.worker = None
        self.progress.setVisible(False)
        self.btn_export.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.status.setText("Export failed: " + message)

    def _cancel(self) -> None:
        if self.worker is not None:
            self.worker.requestInterruption()
            self.status.setText("Cancelling after the current frame…")

    def _open_folder(self) -> None:
        if not self._last_dir:
            return
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl

        QDesktopServices.openUrl(QUrl.fromLocalFile(self._last_dir))
