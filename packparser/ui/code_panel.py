"""Bottom dock, Code tab: connect source code and inspect trigger logic.

The link is read-only.  A local checkout is read with ``git show``/``git grep``
without changing the working tree; a GitLab project is read with the user's own
token and an in-memory repository snapshot.  Credentials stay in memory and are
never written to QSettings, the repository or a clone.

The page deliberately uses separate Local/GitLab connection tabs, a scrollable
connection column and a resizable splitter.  Every label and control therefore
has its own layout slot instead of being packed into two overlapping boxes.
"""

from __future__ import annotations

import html
import os
import re
from datetime import date

from PySide6.QtCore import QSettings, QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..code_link import connect_code
from ..gitlab_link import (
    DEFAULT_GITLAB_URL,
    GitLabClient,
    GitLabError,
    connect_gitlab,
    load_gitlab_prefs,
    normalize_gitlab_url,
    save_gitlab_prefs,
)
from .widgets import ElidingLabel, OverflowBar

SETTING_ROOT = "code_root"
SETTING_REF = "code_ref"


def _safe(value) -> str:
    return html.escape(str(value or ""))


class _Worker(QThread):
    """Run one slow connection/search call without blocking the UI."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:  # noqa: D401
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 - shown to the user, never raised
            self.failed.emit(str(exc))
        else:
            self.done.emit(result)


class CodePanel(QWidget):
    """Connect a local checkout or GitLab project and inspect safety logic."""

    codeChanged = Signal(object)
    busyChanged = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = QSettings("pack-parser", "pack-parser")
        self.project = None
        self.mf4 = None
        self.pack = None
        self._worker: _Worker | None = None
        self._loading_versions = False
        self._busy = False
        self._busy_message = "Reading code..."
        self._pending_action: tuple[str, str] | None = None
        self._connected_project_key = ""
        self._connecting_key = ""

        self._build_header()
        self._build_local_tab()
        self._build_gitlab_tab()
        self._build_left_column()
        self._build_results()
        self._build_layout()
        self._restore_preferences()
        self._set_busy(False)
        self._update_enabled(False)

    # -- construction ------------------------------------------------------

    def _build_header(self) -> None:
        self.title = QLabel("Project code")
        self.title.setObjectName("sectionTitle")
        self.subtitle = QLabel(
            "Read-only code link  |  choose a branch, tag or commit that "
            "matches the recording"
        )
        self.subtitle.setObjectName("muted")
        self.subtitle.setWordWrap(False)

    def _new_button(self, text: str, tooltip: str, slot, primary: bool = False):
        button = QPushButton(text)
        button.setToolTip(tooltip)
        if primary:
            button.setObjectName("primary")
        # clicked(bool) would otherwise be passed as the first argument of
        # _connect_local(ref=...).  Drop the checked flag explicitly.
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _new_version_box(self, tooltip: str) -> QComboBox:
        box = QComboBox()
        box.setEditable(True)
        box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        box.setMinimumContentsLength(24)
        box.setMinimumWidth(190)
        box.setToolTip(tooltip)
        if box.lineEdit() is not None:
            box.lineEdit().setPlaceholderText("branch, tag or commit hash")
        return box

    def _build_local_tab(self) -> None:
        self.local_tab = QWidget()
        lay = QVBoxLayout(self.local_tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(7)

        label = QLabel("Source folder")
        label.setObjectName("fieldLabel")
        self.path_edit = QLineEdit(
            str(self.settings.value(SETTING_ROOT, "", type=str) or "")
        )
        self.path_edit.setPlaceholderText(r"paste a folder, e.g. D:\repos\matrix-v3")
        self.path_edit.setToolTip(
            "Folder containing the source tree. A git checkout is recommended "
            "so branches, tags and old commits can be inspected without changing "
            "the files on disk."
        )
        self.path_edit.returnPressed.connect(self._connect_local)

        self.btn_browse = self._new_button(
            "Browse...", "Choose the source folder", self._browse
        )
        self.btn_local_connect = self._new_button(
            "Connect folder",
            "Read this folder (or the selected version) without changing it",
            self._connect_local,
            primary=True,
        )

        version_label = QLabel("Code version")
        version_label.setObjectName("fieldLabel")
        version_label.setToolTip(
            "Pick a branch, tag or recent commit, or paste a commit hash"
        )
        self.local_version = self._new_version_box(
            "Pick a branch, tag or recent commit, or paste a commit hash. "
            "The checkout on disk is never changed."
        )
        self.local_version.currentIndexChanged.connect(
            lambda _index: self._version_changed("local")
        )
        if self.local_version.lineEdit() is not None:
            self.local_version.lineEdit().returnPressed.connect(self._connect_local)

        self.btn_local_version = self._new_button(
            "Connect version",
            "Read the selected branch, tag or commit",
            self._connect_local,
        )

        hint = ElidingLabel(
            "Local git/SSH credentials are used by git itself. Nothing is cloned "
            "or checked out and no credential is stored by Pack Parser."
        )
        hint.setObjectName("muted")

        lay.addWidget(label)
        lay.addWidget(self.path_edit)
        self.local_controls = OverflowBar(spacing=7)
        self.local_controls.addWidget(self.btn_browse, priority=40)
        self.local_controls.addWidget(self.btn_local_connect, priority=50)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        row.addWidget(self.local_controls, 0)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(version_label)
        lay.addWidget(self.local_version)
        self.version_controls = OverflowBar(spacing=7)
        self.version_controls.addWidget(self.btn_local_version, priority=50)
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(7)
        row2.addWidget(self.version_controls, 0)
        row2.addStretch(1)
        lay.addLayout(row2)
        lay.addWidget(hint)
        lay.addStretch(1)

    def _build_gitlab_tab(self) -> None:
        self.gitlab_tab = QWidget()
        lay = QVBoxLayout(self.gitlab_tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        self.gitlab_url = QLineEdit()
        self.gitlab_url.setPlaceholderText("https://gitlab.example.com")
        self.gitlab_url.setToolTip(
            "Your GitLab server root. Do not put a username or token in this URL."
        )
        self.gitlab_user = QLineEdit()
        self.gitlab_user.setPlaceholderText("username (optional; the token identifies you)")
        self.gitlab_user.setToolTip("Your GitLab username, shown for clarity")
        self.gitlab_token = QLineEdit()
        self.gitlab_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.gitlab_token.setPlaceholderText("personal access token (read_api, read_repository)")
        self.gitlab_token.setToolTip(
            "A personal access token is required by the GitLab API. It stays in "
            "memory only and is never saved by Pack Parser."
        )
        self.btn_token_show = QPushButton("Show")
        self.btn_token_show.setCheckable(True)
        self.btn_token_show.setToolTip("Show or hide the token")
        self.btn_token_show.toggled.connect(self._toggle_token)

        self.gitlab_project = QComboBox()
        self.gitlab_project.setEditable(True)
        self.gitlab_project.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.gitlab_project.setMinimumContentsLength(14)
        self.gitlab_project.setToolTip(
            "Project path (group/project), numeric id, or a project URL. "
            "Use Load to browse repositories."
        )
        self.gitlab_project.lineEdit().setPlaceholderText("group/project or project id")
        self.btn_load_projects = self._new_button(
            "Load",
            "List GitLab projects available to this token",
            self._load_projects,
        )

        self.gitlab_version = self._new_version_box(
            "Pick a branch, tag or recent commit, or paste a commit hash. "
            "The selected commit is read in memory and is never cloned."
        )
        self.gitlab_version.currentIndexChanged.connect(
            lambda _index: self._version_changed("gitlab")
        )
        if self.gitlab_version.lineEdit() is not None:
            self.gitlab_version.lineEdit().returnPressed.connect(self._connect_gitlab)
        self.btn_gitlab_connect = self._new_button(
            "Connect",
            "Validate the token and read the selected project version",
            self._connect_gitlab,
            primary=True,
        )
        self.btn_gitlab_version = self._new_button(
            "Connect version",
            "Read the selected branch, tag or commit",
            self._connect_gitlab,
        )
        for field in (self.gitlab_url, self.gitlab_user, self.gitlab_token):
            field.returnPressed.connect(self._connect_gitlab)
        if self.gitlab_project.lineEdit() is not None:
            self.gitlab_project.lineEdit().returnPressed.connect(self._connect_gitlab)

        self.remember_gitlab = QCheckBox("Remember server and project")
        self.remember_gitlab.setToolTip(
            "Only the GitLab address, username, project path and version are "
            "written to QSettings. The token/password is never written."
        )

        self.btn_forget = self._new_button(
            "Forget GitLab token",
            "Clear the token and any saved non-secret GitLab preferences",
            self._forget_gitlab,
        )
        self.btn_gitlab_login = self._new_button(
            "Open GitLab login",
            "Open the GitLab sign-in page in your browser",
            self._open_gitlab_login,
        )
        self.btn_gitlab_token = self._new_button(
            "Create token",
            "Open the GitLab personal-access-token page; use read_api and "
            "read_repository",
            self._open_gitlab_token,
        )

        def labelled(text: str, widget: QWidget):
            label = QLabel(text)
            label.setObjectName("fieldLabel")
            lay.addWidget(label)
            lay.addWidget(widget)

        labelled("GitLab address", self.gitlab_url)
        portal_row = QHBoxLayout()
        portal_row.setContentsMargins(0, 0, 0, 0)
        portal_row.setSpacing(7)
        self.portal_controls = OverflowBar(spacing=7)
        self.portal_controls.addWidget(self.btn_gitlab_login, priority=50)
        self.portal_controls.addWidget(self.btn_gitlab_token, priority=40)
        portal_row.addWidget(self.portal_controls, 0)
        portal_row.addStretch(1)
        lay.addLayout(portal_row)
        portal_hint = ElidingLabel(
            "The browser login is the normal GitLab sign-in. The app cannot read "
            "browser cookies, so after signing in create a token (read_api, "
            "read_repository) and paste it below; Connect then reads the project."
        )
        portal_hint.setObjectName("muted")
        lay.addWidget(portal_hint)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        user_col = QVBoxLayout()
        user_col.setContentsMargins(0, 0, 0, 0)
        user_col.setSpacing(3)
        user_label = QLabel("Username")
        user_label.setObjectName("fieldLabel")
        user_col.addWidget(user_label)
        user_col.addWidget(self.gitlab_user)
        token_col = QVBoxLayout()
        token_col.setContentsMargins(0, 0, 0, 0)
        token_col.setSpacing(3)
        token_label = QLabel("Personal access token")
        token_label.setObjectName("fieldLabel")
        token_col.addWidget(token_label)
        token_row = QHBoxLayout()
        token_row.setContentsMargins(0, 0, 0, 0)
        token_row.setSpacing(5)
        token_row.addWidget(self.gitlab_token, 1)
        token_row.addWidget(self.btn_token_show)
        token_col.addLayout(token_row)
        row.addLayout(user_col, 1)
        row.addLayout(token_col, 1)
        lay.addLayout(row)

        proj_label = QLabel("Project")
        proj_label.setObjectName("fieldLabel")
        lay.addWidget(proj_label)
        proj_row = QHBoxLayout()
        proj_row.setContentsMargins(0, 0, 0, 0)
        proj_row.setSpacing(7)
        proj_row.addWidget(self.gitlab_project, 1)
        self.project_controls = OverflowBar(spacing=7)
        self.project_controls.addWidget(self.btn_load_projects, priority=40)
        self.project_controls.addWidget(self.btn_gitlab_connect, priority=50)
        proj_row.addWidget(self.project_controls, 0)
        lay.addLayout(proj_row)

        version_label = QLabel("Code version")
        version_label.setObjectName("fieldLabel")
        version_label.setToolTip(
            "Pick a branch, tag or recent commit, or paste a commit hash"
        )
        lay.addWidget(version_label)
        lay.addWidget(self.gitlab_version)
        version_row = QHBoxLayout()
        version_row.setContentsMargins(0, 0, 0, 0)
        version_row.setSpacing(7)
        self.gitlab_version_controls = OverflowBar(spacing=7)
        self.gitlab_version_controls.addWidget(self.btn_gitlab_version, priority=50)
        version_row.addWidget(self.gitlab_version_controls, 0)
        version_row.addStretch(1)
        lay.addLayout(version_row)
        lay.addWidget(self.remember_gitlab)
        self.account_controls = OverflowBar(spacing=7)
        self.account_controls.addWidget(self.btn_forget, priority=30)
        lay.addWidget(self.account_controls)
        hint = ElidingLabel(
            "GitLab API access needs a personal access token with read_api and "
            "read_repository. Plain passwords are not accepted by the API; "
            "a local checkout uses your existing SSH/key credentials instead."
        )
        hint.setObjectName("muted")
        lay.addWidget(hint)
        lay.addStretch(1)

    def _build_left_column(self) -> None:
        self.source_tabs = QTabWidget()
        self.source_tabs.setDocumentMode(True)
        self.source_tabs.addTab(self.local_tab, "Local folder")
        self.source_tabs.addTab(self.gitlab_tab, "GitLab")
        self.source_tabs.setToolTip(
            "Choose a local checkout (uses your git/SSH setup) or a GitLab "
            "project (uses your own token)"
        )

        self.status = QLabel("No project connected")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.RichText)
        self.pack_hint = QLabel(
            "Recordings may belong to an older build. Pick the branch, tag or "
            "commit that matches the recording date."
        )
        self.pack_hint.setObjectName("muted")
        self.pack_hint.setWordWrap(True)
        self.pack_hint.setTextFormat(Qt.TextFormat.RichText)

        self.btn_disconnect = self._new_button(
            "Disconnect code",
            "Remove the current code link (credentials are not affected)",
            self._disconnect,
        )
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(7)
        action_row.addWidget(self.btn_disconnect)
        action_row.addStretch(1)

        # Only the tab body scrolls.  Status, recording hint and the disconnect
        # action stay visible even when the bottom dock is at its minimum height.
        self.left_scroll = QScrollArea()
        self.left_scroll.setObjectName("codeConnectionScroll")
        self.left_scroll.setWidgetResizable(True)
        self.left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.left_scroll.setWidget(self.source_tabs)
        self.left_scroll.setMinimumHeight(170)
        self.left_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self.left_column = QWidget()
        self.left_column.setMinimumWidth(430)
        content_lay = QVBoxLayout(self.left_column)
        content_lay.setContentsMargins(0, 0, 0, 0)
        content_lay.setSpacing(8)
        content_lay.addWidget(self.left_scroll, 1)
        content_lay.addWidget(self.status)
        content_lay.addWidget(self.pack_hint)
        content_lay.addLayout(action_row)

    def _build_results(self) -> None:
        self.result = QTextBrowser()
        self.result.setObjectName("codeResult")
        self.result.setOpenExternalLinks(False)
        self.result.setMinimumWidth(380)
        self.result.setHtml(self._welcome_html())

        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText(
            "Search the selected version, e.g. aeb trigger, inhibit, ttc, ldw"
        )
        self.query_edit.setToolTip("Search the selected source version read-only")
        self.query_edit.returnPressed.connect(self._search)
        self.btn_search = self._new_button(
            "Search", "Search the selected source version", self._search
        )

        self.kind_buttons = []
        kind_row = QHBoxLayout()
        kind_row.setContentsMargins(0, 0, 0, 0)
        kind_row.setSpacing(6)
        kind_label = QLabel("Inspect code:")
        kind_label.setObjectName("fieldLabel")
        kind_row.addWidget(kind_label)
        for kind in ("AEB", "FCW", "LDW"):
            button = QPushButton(kind)
            button.setToolTip(
                f"Show {kind} trigger/inhibit references and matched MF4 values"
            )
            button.clicked.connect(lambda _=False, k=kind: self._inspect(k))
            self.kind_buttons.append(button)
            kind_row.addWidget(button)
        kind_row.addStretch(1)

        search_row = QHBoxLayout()
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.setSpacing(7)
        search_row.addWidget(self.query_edit, 1)
        search_row.addWidget(self.btn_search)

        self.results_panel = QWidget()
        res_lay = QVBoxLayout(self.results_panel)
        res_lay.setContentsMargins(0, 0, 0, 0)
        res_lay.setSpacing(7)
        res_lay.addLayout(search_row)
        res_lay.addLayout(kind_row)
        res_lay.addWidget(self.result, 1)

    def _build_layout(self) -> None:
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(8)
        self.split.addWidget(self.left_column)
        self.split.addWidget(self.results_panel)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([470, 900])

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)
        top.addWidget(self.title)
        top.addWidget(self.subtitle, 1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addWidget(self.split, 1)

    # -- preferences and startup ------------------------------------------

    def _restore_preferences(self) -> None:
        prefs = load_gitlab_prefs(self.settings)
        self.gitlab_url.setText(
            prefs.get("url", "")
            or os.environ.get("GITLAB_URL", "")
            or DEFAULT_GITLAB_URL
        )
        self.gitlab_user.setText(
            prefs.get("user", "") or os.environ.get("GITLAB_USERNAME", "")
        )
        self.gitlab_project.setEditText(prefs.get("project", ""))
        self.gitlab_version.setEditText(prefs.get("ref", ""))
        self.remember_gitlab.setChecked(bool(prefs.get("remember", False)))
        # An environment token is session-only and is never written back.
        env_token = os.environ.get("GITLAB_TOKEN", "")
        if env_token:
            self.gitlab_token.setText(env_token)

        saved = self.path_edit.text().strip()
        saved_ref = str(self.settings.value(SETTING_REF, "", type=str) or "")
        if (
            saved
            and not os.environ.get("PACK_PARSER_NO_RESTORE")
            and os.path.isdir(saved)
        ):
            QTimer.singleShot(30, lambda: self._connect_local(ref=saved_ref, quiet=True))
        else:
            self._update_enabled(False)

    def _save_local_prefs(self) -> None:
        if self.project is not None and self.project.mode == "local":
            self.settings.setValue(SETTING_ROOT, str(self.project.root))
            self.settings.setValue(SETTING_REF, self.project.ref)

    def _save_gitlab_prefs(self) -> None:
        save_gitlab_prefs(
            self.settings,
            self.gitlab_url.text().strip(),
            self.gitlab_user.text().strip(),
            self._gitlab_project_value(),
            self._selected_ref(self.gitlab_version),
            self.remember_gitlab.isChecked(),
        )

    def _forget_gitlab(self) -> None:
        self.gitlab_token.clear()
        self.remember_gitlab.setChecked(False)
        save_gitlab_prefs(self.settings, "", "", "", "", False)
        if self.project is not None and self.project.mode == "gitlab":
            self._clear_project("GitLab token forgotten. Connect again to read code.")
        else:
            self._set_status("GitLab token forgotten; saved GitLab preferences cleared.")
            if self.project is None:
                self.result.setHtml(self._welcome_html())

    # -- GitLab browser portal --------------------------------------------

    def _portal_base(self) -> str:
        raw = self.gitlab_url.text().strip() or DEFAULT_GITLAB_URL
        try:
            web_url, _api = normalize_gitlab_url(raw)
            return web_url.rstrip("/")
        except GitLabError:
            return DEFAULT_GITLAB_URL

    def _open_portal_url(self, url: str, label: str) -> None:
        if QDesktopServices.openUrl(QUrl(url)):
            self._set_status(
                f"Opened {label} in your browser. Sign in there, then create a "
                "token and paste it here.",
                ok=True,
            )
        else:
            self._set_status(f"Could not open the {label} in a browser.", error=True)

    def _open_gitlab_login(self) -> None:
        self._open_portal_url(self._portal_base(), "GitLab login page")
        self.gitlab_token.setFocus()

    def _open_gitlab_token(self) -> None:
        base = self._portal_base()
        self._open_portal_url(
            base + "/-/user_settings/personal_access_tokens",
            "GitLab personal-access-token page",
        )
        self.gitlab_token.setFocus()

    # -- local connection --------------------------------------------------

    def _browse(self) -> None:
        start = self.path_edit.text().strip() or str(os.path.expanduser("~"))
        folder = QFileDialog.getExistingDirectory(
            self, "Select project source folder", start
        )
        if folder:
            self.path_edit.setText(folder)
            self._connect_local()

    def _selected_ref(self, combo: QComboBox) -> str:
        text = combo.currentText().strip()
        index = combo.currentIndex()
        if index >= 0 and text == combo.itemText(index):
            data = combo.itemData(index)
            if data is not None:
                return str(data)
        return text

    def _same_local_root(self, root: str) -> bool:
        if self.project is None or self.project.mode != "local":
            return False
        try:
            return os.path.normcase(os.path.realpath(root)) == os.path.normcase(
                os.path.realpath(str(self.project.root))
            )
        except OSError:
            return False

    def _connect_local(self, ref: str | None = None, quiet: bool = False) -> None:
        if self._worker is not None:
            return
        root = self.path_edit.text().strip()
        if not root:
            self._set_status("Enter a source folder or use Browse.", error=True)
            return
        if ref is None:
            selected = self._selected_ref(self.local_version)
            if self.project is not None and not self._same_local_root(root):
                selected = ""
        else:
            selected = str(ref)
        try:
            project = connect_code(root, selected)
        except (OSError, ValueError, GitLabError) as exc:
            self._clear_project(f"Local connection failed: {exc}")
            self._set_status(f"Local connection failed: {_safe(exc)}", error=True)
            return
        self._apply_project(project)
        self._set_status(
            f"Connected local code: {_safe(project.root.name)}"
            f"  |  {_safe(project.ref_label)}"
            + (f"  |  commit {_safe(project.commit)}" if project.commit else ""),
            ok=True,
        )
        self._run_pending_if_ready()

    # -- GitLab connection -------------------------------------------------

    def _gitlab_project_value(self) -> str:
        combo = self.gitlab_project
        text = combo.currentText().strip()
        index = combo.currentIndex()
        if index >= 0 and text == combo.itemText(index):
            data = combo.itemData(index)
            if data:
                return str(data)
        return text

    def _gitlab_inputs(self):
        url = self.gitlab_url.text().strip()
        token = self.gitlab_token.text().strip()
        project = self._gitlab_project_value()
        if not url:
            raise GitLabError("enter your GitLab address")
        if not token:
            raise GitLabError("enter a personal access token")
        if not project:
            raise GitLabError("choose or paste a GitLab project (group/project)")
        return url, token, project

    def _connect_gitlab(self, ref: str | None = None, quiet: bool = False) -> None:
        if self._worker is not None:
            return
        try:
            url, token, project_value = self._gitlab_inputs()
        except GitLabError as exc:
            self._set_status(str(exc), error=True)
            return
        key = f"{url}|{project_value}"
        self._connecting_key = key
        if ref is None:
            selected = self._selected_ref(self.gitlab_version)
            if self.project is not None and key != self._connected_project_key:
                selected = ""
        else:
            selected = str(ref)
        self._save_gitlab_prefs()
        self._set_status("Connecting to GitLab (read-only)...")
        self._start_worker(
            lambda: connect_gitlab(
                url,
                token,
                project_value,
                selected,
                username=self.gitlab_user.text().strip(),
            ),
            self._on_gitlab_connected,
            lambda message: self._on_connect_failed("GitLab", message),
            message="Connecting to GitLab (read-only)...",
        )

    def _on_gitlab_connected(self, project) -> None:
        if getattr(project, "mode", "") != "gitlab":
            self._on_connect_failed("GitLab", "unexpected connection result")
            return
        self._connected_project_key = self._connecting_key
        self._apply_project(project)
        self._save_gitlab_prefs()
        self._set_status(
            f"Connected GitLab: {_safe(project.project_path.rsplit('/', 1)[-1])}"
            f"  |  {_safe(project.ref_label)}"
            f"  |  commit {_safe(project.commit)}"
            + (f"  |  {_safe(project.commit_date)}" if project.commit_date else ""),
            ok=True,
        )

    def _load_projects(self) -> None:
        if self._worker is not None:
            return
        try:
            url = self.gitlab_url.text().strip()
            token = self.gitlab_token.text().strip()
            if not url:
                raise GitLabError("enter your GitLab address")
            if not token:
                raise GitLabError("enter a personal access token")
        except GitLabError as exc:
            self._set_status(str(exc), error=True)
            return
        search = self.gitlab_project.currentText().strip()
        if "/" in search:
            search = ""
        self._set_status("Loading GitLab projects...")
        self._start_worker(
            lambda: GitLabClient(
                url, token, username=self.gitlab_user.text().strip()
            ).projects(search=search, limit=100),
            self._on_projects_loaded,
            lambda message: self._on_connect_failed("GitLab", message),
            message="Loading GitLab projects...",
        )

    def _on_projects_loaded(self, rows) -> None:
        rows = list(rows or [])
        current = self._gitlab_project_value()
        self.gitlab_project.blockSignals(True)
        self.gitlab_project.clear()
        for row in rows:
            path = str(row.get("path_with_namespace") or row.get("path") or "")
            name = str(row.get("name") or path)
            if path:
                self.gitlab_project.addItem(f"{name}  -  {path}", path)
        self.gitlab_project.clearEditText()
        self.gitlab_project.setEditText(current)
        if current and self.gitlab_project.findData(current) < 0:
            self.gitlab_project.addItem(current, current)
        self.gitlab_project.blockSignals(False)
        self._set_status(
            f"Loaded {len(rows)} GitLab project(s). Choose one, then press Connect."
        )

    # -- common connection state ------------------------------------------

    def _apply_project(self, project) -> None:
        self.project = project
        self._populate_versions(project)
        self._update_enabled(True)
        if project.mode == "local":
            self.source_tabs.setCurrentIndex(0)
            self._save_local_prefs()
        else:
            self.source_tabs.setCurrentIndex(1)
        self._refresh_pack_hint()
        self.result.setHtml(self._connected_html(project))
        self.codeChanged.emit(project)

    def _populate_versions(self, project) -> None:
        combo = self.local_version if project.mode == "local" else self.gitlab_version
        self._loading_versions = True
        combo.blockSignals(True)
        combo.clear()
        try:
            versions = project.versions()
        except Exception:  # noqa: BLE001 - listing is optional; connection still works
            versions = []
        for version in versions:
            label = version.label
            if version.kind == "working":
                label = "Working tree (current files, no checkout change)"
            combo.addItem(label, version.ref)
        index = combo.findData(project.ref or "")
        if index < 0 and project.ref:
            combo.addItem(project.ref, project.ref)
            index = combo.count() - 1
        combo.setCurrentIndex(max(0, index))
        combo.blockSignals(False)
        self._loading_versions = False

    def _clear_project(self, message: str = "No project connected") -> None:
        self.project = None
        self._connected_project_key = ""
        self._pending_action = None
        self.local_version.blockSignals(True)
        self.local_version.clear()
        self.local_version.blockSignals(False)
        self.gitlab_version.blockSignals(True)
        self.gitlab_version.clear()
        self.gitlab_version.blockSignals(False)
        self._update_enabled(False)
        self._refresh_pack_hint()
        self._set_status(message)
        self.result.setHtml(self._welcome_html())
        self.codeChanged.emit(None)

    def _disconnect(self) -> None:
        self._clear_project("Code link disconnected. Credentials were not changed.")

    def _version_changed(self, mode: str) -> None:
        if self._loading_versions or self.project is None or self._worker is not None:
            return
        if self.project.mode != mode:
            return
        if mode == "local":
            self._connect_local()
        else:
            self._connect_gitlab()

    # -- workers -----------------------------------------------------------

    def _start_worker(self, fn, on_done, on_failed, message: str | None = None) -> bool:
        if self._worker is not None:
            return False
        worker = _Worker(fn, self)
        worker.done.connect(on_done)
        worker.failed.connect(on_failed)
        worker.finished.connect(self._worker_finished)
        self._worker = worker
        self._set_busy(True, message or "Reading code...")
        worker.start()
        return True

    def _worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self._set_busy(False)
        self._run_pending_if_ready()

    def _run_pending_if_ready(self) -> None:
        if self.project is None or self._pending_action is None or self._worker is not None:
            return
        action = self._pending_action
        self._pending_action = None
        QTimer.singleShot(0, lambda: self._run_pending(action))

    def _run_pending(self, action: tuple[str, str]) -> None:
        if action[0] == "search":
            self.query_edit.setText(action[1])
            self._search()
        elif action[0] == "inspect":
            self._inspect(action[1])

    def _on_connect_failed(self, label: str, message: str) -> None:
        self._pending_action = None
        if self.project is None:
            self._clear_project(f"{label} connection failed: {message}")
        self._set_status(f"{label} connection failed: {_safe(message)}", error=True)

    def stop(self) -> None:
        """Ask a running GitLab worker to finish before the window closes."""
        worker = self._worker
        if worker is None or not worker.isRunning():
            return
        worker.requestInterruption()
        if not worker.wait(5000):
            worker.terminate()
            worker.wait(1000)

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        if message:
            self._busy_message = str(message)
        self._busy = bool(busy)
        action_buttons = [
            self.btn_browse,
            self.btn_local_connect,
            self.btn_local_version,
            self.btn_load_projects,
            self.btn_gitlab_connect,
            self.btn_gitlab_version,
            self.btn_forget,
            self.btn_gitlab_login,
            self.btn_gitlab_token,
            self.btn_disconnect,
            self.btn_search,
            *self.kind_buttons,
        ]
        for button in action_buttons:
            button.setEnabled(not busy)
        for combo in (self.local_version, self.gitlab_version):
            combo.setEnabled(not busy and self.project is not None)
        self.query_edit.setEnabled(not busy and self.project is not None)
        self.busyChanged.emit(self._busy, self._busy_message)

    def _update_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled) and not self._busy
        self.local_version.setEnabled(enabled)
        self.gitlab_version.setEnabled(enabled)
        self.query_edit.setEnabled(enabled)
        self.btn_search.setEnabled(enabled)
        for button in self.kind_buttons:
            button.setEnabled(enabled)
        self.btn_disconnect.setEnabled(enabled or self.project is not None)
        self.btn_forget.setEnabled(not self._busy)

    def _toggle_token(self, shown: bool) -> None:
        self.gitlab_token.setEchoMode(
            QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
        )
        self.btn_token_show.setText("Hide" if shown else "Show")

    # -- status / pack hint ------------------------------------------------

    def _set_status(self, text: str, ok: bool = False, error: bool = False) -> None:
        color = "#7bd88f" if ok else ("#ff7b72" if error else "#9aa2ad")
        self.status.setText(f"<span style='color:{color}'>{_safe(text)}</span>")

    def set_pack(self, pack) -> None:
        """Remember the recording so the UI can compare its date with a commit."""
        self.pack = pack
        self._refresh_pack_hint()

    @staticmethod
    def _pack_date(pack) -> date | None:
        if pack is None:
            return None
        try:
            name = str(getattr(pack, "path", "") or "")
        except Exception:  # noqa: BLE001
            return None
        match = re.search(r"(20\d{2})(\d{2})(\d{2})", name)
        if not match:
            return None
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None

    @staticmethod
    def _commit_date(project) -> date | None:
        value = str(getattr(project, "commit_date", "") or "")[:10]
        if not value:
            return None
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None

    def _refresh_pack_hint(self) -> None:
        recording = self._pack_date(self.pack)
        project = self.project
        if recording is None and project is None:
            self.pack_hint.setText(
                "Recordings may belong to an older build. Pick the branch, tag or "
                "commit that matches the recording date."
            )
            return
        pieces = []
        if recording is not None:
            pieces.append(f"Recording date: {recording.isoformat()}.")
        commit = self._commit_date(project) if project is not None else None
        if project is not None:
            pieces.append(
                f"Selected code: {project.ref_label}"
                + (f" ({project.commit})" if getattr(project, "commit", "") else "")
                + (f", commit date {commit.isoformat()}." if commit else ".")
            )
        color = "#9aa2ad"
        if recording is not None and commit is not None:
            delta = (commit - recording).days
            if delta > 7:
                pieces.append(
                    f"The selected commit is {delta} days newer than the recording; "
                    "choose an older commit if the pack came from an earlier build."
                )
                color = "#d29922"
            elif delta < -400:
                pieces.append(
                    "The selected commit is much older than the recording; check "
                    "that it is the build you want to inspect."
                )
                color = "#d29922"
            else:
                pieces.append("The selected commit date is close to the recording.")
        self.pack_hint.setText(
            f"<span style='color:{color}'>{_safe(' '.join(pieces))}</span>"
        )

    # -- rendering ---------------------------------------------------------

    def _welcome_html(self) -> str:
        return (
            "<p style='color:#9aa2ad'>Connect a local checkout or a GitLab project "
            "to inspect AEB/FCW/LDW trigger and inhibit code.</p>"
            "<p style='color:#9aa2ad'>The link is read-only. Local git uses your "
            "existing SSH/key setup; GitLab uses your own token. Credentials are "
            "never stored by Pack Parser.</p>"
        )

    def _connected_html(self, project) -> str:
        rows = [
            ("Source", "local checkout" if project.mode == "local" else "GitLab"),
            ("Location", str(project.root)),
            ("Version", project.ref_label),
            ("Commit", getattr(project, "commit", "") or "-"),
            ("Commit date", getattr(project, "commit_date", "") or "-"),
            ("Subject", getattr(project, "commit_subject", "") or "-"),
        ]
        if getattr(project, "origin_url", ""):
            rows.append(("Remote", project.origin_url))
        body = "".join(
            f"<tr><td style='color:#9aa2ad;padding-right:10px'>{_safe(key)}</td>"
            f"<td>{_safe(value)}</td></tr>"
            for key, value in rows
        )
        return (
            "<p style='color:#7bd88f'><b>Code link ready.</b></p>"
            f"<table>{body}</table>"
            "<p style='color:#9aa2ad'>Use Inspect code or open Explain on an event. "
            "Choose another branch, tag or commit hash to inspect a different build.</p>"
        )

    def _render_hits(self, title: str, hits: list[dict], limit: int = 40) -> str:
        if not hits:
            return "<p style='color:#9aa2ad'>No matching lines.</p>"
        parts = [f"<p style='color:#9aa2ad'>{_safe(title)}</p><ol>"]
        for hit in hits[:limit]:
            context = ""
            for item in (hit.get("context") or [])[:9]:
                line_no = item.get("line", "")
                if line_no == hit.get("line"):
                    continue
                text = str(item.get("text", ""))[:300]
                color = "#c9d1d9"
                context += (
                    f"<br><code style='color:#8b949e'>{_safe(line_no):>4}</code>"
                    f" <code style='color:{color}'>{_safe(text)}</code>"
                )
            parts.append(
                "<li><code>"
                f"{_safe(hit.get('path', ''))}:{_safe(hit.get('line', ''))}"
                "</code><br>"
                f"<code style='color:#c9d1d9'>{_safe(str(hit.get('text', ''))[:360])}</code>"
                f"{context}"
                "</li>"
            )
        if len(hits) > limit:
            parts.append(f"<li style='color:#9aa2ad'>... {len(hits) - limit} more</li>")
        parts.append("</ol>")
        return "".join(parts)

    def _version_banner(self, evidence: dict) -> str:
        pieces = [
            str(evidence.get("root") or ""),
            str(evidence.get("ref") or ""),
            str(evidence.get("commit") or ""),
        ]
        if evidence.get("commit_date"):
            pieces.append(str(evidence["commit_date"]))
        text = "  |  ".join(piece for piece in pieces if piece)
        return f"<p style='color:#9aa2ad'>{_safe(text)}</p>" if text else ""

    def _thresholds_html(self, thresholds: list[dict]) -> str:
        if not thresholds:
            return ""
        rows = []
        for item in thresholds[:24]:
            rows.append(
                "<tr>"
                f"<td>{_safe(item.get('path'))}:{_safe(item.get('line'))}</td>"
                f"<td>{_safe(item.get('role'))}</td>"
                f"<td>{_safe(item.get('operator'))} {_safe(item.get('value'))}</td>"
                f"<td><code>{_safe(str(item.get('text', ''))[:180])}</code></td>"
                "</tr>"
            )
        return (
            "<p style='color:#9aa2ad'>Values written in the code</p>"
            "<table cellspacing='0' cellpadding='3'>"
            "<tr><th>source</th><th>role</th><th>condition</th><th>line</th></tr>"
            + "".join(rows)
            + "</table>"
        )

    def _conditions_html(self, conditions: list[dict]) -> str:
        if not conditions:
            return ""
        rows = []
        for item in conditions[:20]:
            met = item.get("condition_met")
            state = "-" if met is None else ("met" if met else "not met")
            rows.append(
                "<tr>"
                f"<td>{_safe(item.get('signal'))}</td>"
                f"<td>{_safe(item.get('role'))}</td>"
                f"<td>{_safe(item.get('operator'))} {_safe(item.get('value'))}</td>"
                f"<td>{_safe(item.get('at_value'))}</td>"
                f"<td>{_safe(state)}</td>"
                f"<td>{_safe(item.get('path'))}:{_safe(item.get('line'))}</td>"
                "</tr>"
            )
        return (
            "<p style='color:#9aa2ad'>Trigger/inhibit conditions found in code</p>"
            "<table cellspacing='0' cellpadding='3'>"
            "<tr><th>signal</th><th>role</th><th>code condition</th>"
            "<th>MF4 value</th><th>state</th><th>source</th></tr>"
            + "".join(rows)
            + "</table>"
        )

    def _signals_html(self, signals: list[dict]) -> str:
        rows = []
        for item in signals[:10]:
            if item.get("error"):
                continue
            rows.append(
                "<tr>"
                f"<td>{_safe(item.get('signal'))}</td>"
                f"<td>{_safe(item.get('role', 'related'))}</td>"
                f"<td>{_safe(item.get('at_value'))}</td>"
                f"<td>{_safe(item.get('min'))} ... {_safe(item.get('max'))}</td>"
                f"<td>{'active' if item.get('active') else 'inactive'}</td>"
                "</tr>"
            )
        if not rows:
            return (
                "<p style='color:#9aa2ad'>No MF4 signal was matched. Load an MF4 "
                "and open Explain on an event for a specific time window.</p>"
            )
        return (
            "<p style='color:#9aa2ad'>Matched MF4 signals</p>"
            "<table cellspacing='0' cellpadding='3'>"
            "<tr><th>signal</th><th>role</th><th>at start</th><th>range</th>"
            "<th>state</th></tr>" + "".join(rows) + "</table>"
        )

    # -- actions -----------------------------------------------------------

    def _search(self) -> None:
        if self.project is None:
            query = self.query_edit.text().strip()
            self._pending_action = ("search", query) if query else None
            if self.source_tabs.currentIndex() == 0:
                self._connect_local()
            else:
                self._connect_gitlab()
            return
        if self._worker is not None:
            return
        query = self.query_edit.text().strip()
        if not query:
            self.result.setHtml(
                "<p style='color:#9aa2ad'>Type a search term or use one of the "
                "Inspect code buttons.</p>"
            )
            return
        project = self.project
        if project.mode == "local":
            try:
                hits = project.search(query, limit=120)
            except Exception as exc:  # noqa: BLE001
                self.result.setHtml(
                    f"<p style='color:#ff7b72'>Search failed: {_safe(exc)}</p>"
                )
                return
            self._render_search(project, query, hits)
            return
        self._set_status("Searching GitLab code...")
        self._start_worker(
            lambda: project.search(query, limit=120),
            lambda hits: self._render_search(project, query, hits),
            lambda message: self._query_failed("Search", message),
            message="Searching the selected code version...",
        )

    def _render_search(self, project, query: str, hits) -> None:
        hits = list(hits or [])
        self.result.setHtml(
            f"<h3>{_safe(query)}</h3>"
            f"<p style='color:#9aa2ad'>{len(hits)} matching line(s) in "
            f"{_safe(project.display_name)}</p>"
            + self._version_banner({
                "root": project.root,
                "ref": project.ref_label,
                "commit": getattr(project, "commit", ""),
                "commit_date": getattr(project, "commit_date", ""),
            })
            + self._render_hits("Matches", [hit.to_dict() for hit in hits])
        )
        if self.project is not None and self.project.mode == "gitlab":
            self._set_status("Search complete.", ok=True)

    def _inspect(self, kind: str) -> None:
        if self.project is None:
            self._pending_action = ("inspect", kind)
            if self.source_tabs.currentIndex() == 0:
                self._connect_local()
            else:
                self._connect_gitlab()
            return
        if self._worker is not None:
            return
        project = self.project
        if project.mode == "local":
            try:
                evidence = project.evidence(kind, self.mf4)
            except Exception as exc:  # noqa: BLE001
                self.result.setHtml(
                    f"<p style='color:#ff7b72'>Inspection failed: {_safe(exc)}</p>"
                )
                return
            self._render_evidence(evidence, kind)
            return
        self._set_status(f"Reading {kind} trigger/inhibit code from GitLab...")
        self._start_worker(
            lambda: project.evidence(kind, self.mf4),
            lambda evidence: self._render_evidence(evidence, kind),
            lambda message: self._query_failed("Inspection", message),
            message=f"Inspecting {kind} trigger/inhibit code...",
        )

    def _query_failed(self, label: str, message: str) -> None:
        self.result.setHtml(
            f"<p style='color:#ff7b72'>{_safe(label)} failed: {_safe(message)}</p>"
        )
        self._set_status(f"{label} failed: {_safe(message)}", error=True)

    def _conclusion_html(self, conclusion: dict) -> str:
        if not conclusion:
            return ""
        status = str(conclusion.get("status", "inconclusive") or "inconclusive")
        colour = {
            "triggered": "#ff7b72",
            "inhibited": "#7bd88f",
            "mixed": "#e3b341",
        }.get(status, "#e3b341")
        headline = str(
            conclusion.get("headline")
            or "Not enough data to conclude whether this event was triggered or "
               "inhibited."
        )
        parts = [
            "<div style='margin:8px 0;padding:9px;border:1px solid "
            f"{colour};border-radius:6px'>"
            f"<p style='margin:0;color:{colour}'><b>{_safe(headline)}</b></p>"
        ]
        for reason in (conclusion.get("reasons") or [])[:8]:
            parts.append(
                f"<p style='margin:2px 0;color:#c9ced6'>• {_safe(reason)}</p>"
            )
        for missing in (conclusion.get("missing") or [])[:4]:
            parts.append(
                "<p style='margin:2px 0;color:#e3b341'>Missing data: "
                f"{_safe(missing)}</p>"
            )
        parts.append("</div>")
        return "".join(parts)

    def _render_evidence(self, evidence: dict, kind: str) -> None:
        warnings = evidence.get("warnings") or []
        warning_html = "".join(
            f"<p style='color:#d29922'>{_safe(item)}</p>" for item in warnings
        )
        parts = [
            f"<h3>{_safe(kind)} code check</h3>",
            self._version_banner(evidence),
            self._conclusion_html(evidence.get("conclusion") or {}),
            f"<p><b>{_safe(evidence.get('verdict', ''))}</b></p>",
            warning_html,
            self._thresholds_html(evidence.get("thresholds") or []),
            self._conditions_html(evidence.get("conditions") or []),
            self._signals_html(evidence.get("signals") or []),
            self._render_hits(
                "Trigger/inhibit references", evidence.get("hits") or []
            ),
        ]
        self.result.setHtml("".join(parts))
        if self.project is not None and self.project.mode == "gitlab":
            self._set_status(f"{kind} inspection complete.", ok=True)

    def set_mf4(self, mf4) -> None:
        """Keep the optional MF4 reference so Inspect can compare values."""
        self.mf4 = mf4
