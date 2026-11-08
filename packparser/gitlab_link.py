"""Read-only GitLab connection for the code inspector.

The connector talks to a user's own GitLab server with their own personal access
token.  It never writes the token to disk, never puts it in a URL and never
clones or checks out a repository.  Repository snapshots and file reads stay in
memory (or use the API on demand), so credentials on one PC cannot leak into a
clone of this project.

Two access paths are supported:

* a GitLab API token (recommended, scope ``read_api`` and ``read_repository``);
* a local checkout, handled by :mod:`packparser.code_link`, which uses the
  user's existing git/SSH credentials.

The class exposes the same methods as :class:`packparser.code_link.CodeProject`
so Explain, the agent and the MCP tools work identically with local and remote
code.
"""

from __future__ import annotations

import io
import json
import os
import re
import socket
import ssl
import tarfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .code_link import (
    CODE_SUFFIXES,
    CodeHit,
    CodeProject,
    CodeVersion,
    _is_source,
    _skip_path,
)

__all__ = [
    "DEFAULT_GITLAB_URL",
    "GitLabClient",
    "GitLabError",
    "GitLabProject",
    "connect_gitlab",
    "normalize_gitlab_url",
    "load_gitlab_prefs",
    "save_gitlab_prefs",
]

#: The SWM GitLab used by the Code tab portal.
DEFAULT_GITLAB_URL = "https://gitlab.sw-motion.cn"

#: Non-secret preferences.  The token/password is deliberately absent.
GITLAB_SETTING_URL = "gitlab_url"
GITLAB_SETTING_USER = "gitlab_user"
GITLAB_SETTING_PROJECT = "gitlab_project"
GITLAB_SETTING_REF = "gitlab_ref"
GITLAB_SETTING_REMEMBER = "gitlab_remember"

#: Hard limits keep a hostile or accidental huge repository from exhausting RAM.
MAX_ARCHIVE_BYTES = 160 * 1024 * 1024
MAX_FILE_BYTES = 3 * 1024 * 1024
MAX_ARCHIVE_FILES = 12_000
MAX_ARCHIVE_TOTAL_BYTES = 350 * 1024 * 1024
MAX_TREE_FILES = 10_000
MAX_CACHE_CHARS = 40_000_000

_SHA = re.compile(r"^[0-9a-fA-F]{7,40}$")


def normalize_gitlab_url(base: str) -> tuple[str, str]:
    """Return ``(web_url, api_url)`` for a user-entered GitLab address.

    Credentials in the URL are rejected: the token belongs in the token field,
    not in a URL that might be copied into logs or a bug report.
    """
    value = str(base or "").strip().strip('"').strip("'").rstrip("/")
    if not value:
        raise GitLabError("enter your GitLab address, e.g. https://gitlab.example.com")
    if value.startswith(("ssh://", "git@")):
        raise GitLabError(
            "SSH remotes use your existing key through the Local folder tab; "
            "the GitLab tab needs an http(s) address and a personal access token"
        )
    if not value.startswith(("http://", "https://")):
        value = "https://" + value
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise GitLabError("the GitLab address is not a valid http(s) URL")
    if parts.username or parts.password:
        raise GitLabError(
            "do not put a username or password in the GitLab URL; use the "
            "username and token fields instead"
        )
    if parts.query or parts.fragment:
        raise GitLabError("the GitLab address must not contain a query or fragment")
    path = parts.path.rstrip("/")
    if path.endswith("/api/v4"):
        path = path[: -len("/api/v4")]
    web = urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    return web, web.rstrip("/") + "/api/v4"


def _redact(value: str) -> str:
    """Best-effort removal of a token from an error string."""
    text = str(value or "")
    text = re.sub(r"(PRIVATE-TOKEN|Authorization|Bearer)\s*[:=]\s*\S+",
                  r"\1: ***", text, flags=re.IGNORECASE)
    return text[:600]


class GitLabError(Exception):
    """A GitLab request failed; the message never contains the token."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(_redact(message))
        self.status = int(status or 0)


def _opener():
    proxy = (
        os.environ.get("PROXY_URL")
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
    )
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    return urllib.request.build_opener()


def _describe_http(exc: urllib.error.HTTPError) -> str:
    detail = ""
    try:
        body = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(body)
            detail = (
                payload.get("message")
                or payload.get("error")
                or payload.get("error_description")
                or body[:300]
            )
        except json.JSONDecodeError:
            detail = body[:300]
    except Exception:  # noqa: BLE001
        pass
    hints = {
        401: "GitLab rejected the token (401). Use a personal access token with "
             "read_api and read_repository scopes.",
        403: "the token is valid but lacks permission for this repository (403).",
        404: "the repository, branch or commit was not found (404). Check the "
             "project path and the selected version.",
        429: "GitLab rate-limited the request (429). Wait and retry.",
    }
    text = hints.get(exc.code, f"GitLab returned HTTP {exc.code}")
    return f"{text} [{_redact(str(detail))}]" if detail else text


class GitLabClient:
    """Minimal read-only GitLab v4 API client using only the standard library."""

    def __init__(self, base: str, token: str, username: str = "",
                 timeout: float = 25.0):
        self.web_url, self.api_url = normalize_gitlab_url(base)
        token = str(token or "").strip().strip('"').strip("'")
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise GitLabError(
                "enter a personal access token with read_api and read_repository "
                "scopes (GitLab does not accept a plain password for API reads)"
            )
        if "\n" in token or "\r" in token:
            raise GitLabError("the GitLab token contains a line break")
        self.token = token
        self.username = str(username or "").strip()
        self.timeout = float(timeout)
        self._user: dict | None = None

    # -- transport ---------------------------------------------------------

    def _request(self, path: str, params: dict | None = None, *,
                 raw: bool = False, max_bytes: int = 0) -> object:
        url = self.api_url + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None and v != ""}
            if clean:
                url += "?" + urllib.parse.urlencode(clean, doseq=True)
        headers = {
            "Accept": "application/json",
            "User-Agent": "pack-parser-code-link",
            "PRIVATE-TOKEN": self.token,
        }
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with _opener().open(request, timeout=self.timeout) as response:
                if raw:
                    length = response.headers.get("Content-Length")
                    if length and int(length) > max_bytes > 0:
                        raise GitLabError(
                            f"the selected repository snapshot is larger than "
                            f"{max_bytes // (1024 * 1024)} MB; use a narrower "
                            "commit or a local checkout"
                        )
                    data = response.read(max_bytes + 1 if max_bytes else -1)
                    if max_bytes and len(data) > max_bytes:
                        raise GitLabError(
                            f"the selected repository snapshot is larger than "
                            f"{max_bytes // (1024 * 1024)} MB"
                        )
                    return data
                body = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            message = _describe_http(exc)
            # Even a custom proxy must never echo the token back to the user.
            if self.token:
                message = message.replace(self.token, "***")
            raise GitLabError(message, exc.code) from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, ssl.SSLError):
                raise GitLabError(
                    f"TLS certificate error talking to {self.web_url}: {reason}"
                ) from exc
            if isinstance(reason, socket.gaierror):
                raise GitLabError(
                    f"DNS lookup failed for {self.web_url}: {reason}"
                ) from exc
            if isinstance(reason, socket.timeout):
                raise GitLabError(f"timeout talking to {self.web_url}") from exc
            raise GitLabError(
                f"network error talking to {self.web_url}: {reason}"
            ) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise GitLabError(f"timeout talking to {self.web_url}") from exc
        if not body.strip():
            return {}
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            head = body.lstrip()[:200].lower()
            if head.startswith("<!doctype") or "<html" in head:
                raise GitLabError(
                    f"{self.web_url} answered with a web page, not the GitLab API. "
                    "Check the server address."
                ) from exc
            raise GitLabError("GitLab answered with something that is not JSON") from exc

    def _json(self, path: str, params: dict | None = None) -> object:
        return self._request(path, params, raw=False)

    # -- API ---------------------------------------------------------------

    def current_user(self) -> dict:
        if self._user is None:
            data = self._json("/user")
            if not isinstance(data, dict):
                raise GitLabError("GitLab did not return a user record")
            self._user = data
        return dict(self._user)

    def projects(self, search: str = "", limit: int = 100) -> list[dict]:
        data = self._json("/projects", {
            "membership": "true",
            "simple": "true",
            "per_page": max(1, min(100, int(limit))),
            "order_by": "last_activity_at",
            "sort": "desc",
            "search": search or None,
        })
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def project(self, project: str) -> dict:
        data = self._json("/projects/" + urllib.parse.quote(str(project), safe=""))
        if not isinstance(data, dict):
            raise GitLabError("GitLab did not return a project record")
        return data

    def branches(self, project_id: int | str) -> list[dict]:
        data = self._json(
            f"/projects/{_pid(project_id)}/repository/branches",
            {"per_page": 100},
        )
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def tags(self, project_id: int | str) -> list[dict]:
        data = self._json(
            f"/projects/{_pid(project_id)}/repository/tags",
            {"per_page": 100},
        )
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def commits(self, project_id: int | str, ref: str = "",
                limit: int = 100) -> list[dict]:
        data = self._json(
            f"/projects/{_pid(project_id)}/repository/commits",
            {
                "ref_name": ref or None,
                "per_page": max(1, min(100, int(limit))),
            },
        )
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def commit(self, project_id: int | str, sha: str) -> dict:
        data = self._json(
            f"/projects/{_pid(project_id)}/repository/commits/"
            + urllib.parse.quote(str(sha), safe="")
        )
        if not isinstance(data, dict):
            raise GitLabError("GitLab did not return a commit record")
        return data

    def resolve_commit(self, project_id: int | str, ref: str,
                       default_branch: str = "") -> dict:
        """Resolve a branch, tag or full/short hash to a commit record."""
        selected = str(ref or default_branch or "HEAD").strip()
        if _SHA.fullmatch(selected):
            try:
                return self.commit(project_id, selected)
            except GitLabError as exc:
                if exc.status != 404:
                    raise
        rows = self.commits(project_id, selected, limit=1)
        if rows:
            return rows[0]
        # A tag or branch that has no commits response still usually exists.
        for getter in (self.branches, self.tags):
            try:
                for row in getter(project_id):
                    commit = row.get("commit") or {}
                    name = row.get("name", "")
                    if name == selected or commit.get("id", "").startswith(selected):
                        return commit
            except GitLabError as exc:
                if exc.status not in (403, 404):
                    raise
        raise GitLabError(f"unknown GitLab version: {selected}", 404)

    def tree(self, project_id: int | str, ref: str,
             limit: int = MAX_TREE_FILES) -> list[str]:
        files: list[str] = []
        page = 1
        while len(files) < limit:
            data = self._json(
                f"/projects/{_pid(project_id)}/repository/tree",
                {
                    "ref": ref,
                    "recursive": "true",
                    "per_page": 100,
                    "page": page,
                },
            )
            if not isinstance(data, list) or not data:
                break
            for item in data:
                if isinstance(item, dict) and item.get("type") == "blob":
                    path = str(item.get("path", ""))
                    if path and _is_source(path) and not _skip_path(path):
                        files.append(path)
                        if len(files) >= limit:
                            break
            if len(data) < 100:
                break
            page += 1
        return files

    def archive(self, project_id: int | str, ref: str) -> bytes:
        return self._request(
            f"/projects/{_pid(project_id)}/repository/archive.tar.gz",
            {"sha": ref},
            raw=True,
            max_bytes=MAX_ARCHIVE_BYTES,
        )

    def raw_file(self, project_id: int | str, ref: str, path: str) -> str:
        data = self._request(
            f"/projects/{_pid(project_id)}/repository/files/"
            + urllib.parse.quote(str(path), safe="")
            + "/raw",
            {"ref": ref},
            raw=True,
            max_bytes=MAX_FILE_BYTES,
        )
        return data.decode("utf-8", "replace")

    def search_blobs(self, project_id: int | str, query: str, ref: str,
                     limit: int = 100) -> list[dict] | None:
        try:
            data = self._json(
                f"/projects/{_pid(project_id)}/search",
                {
                    "scope": "blobs",
                    "search": query,
                    "ref": ref,
                    "per_page": max(1, min(100, int(limit))),
                },
            )
        except GitLabError as exc:
            if exc.status in (400, 403, 404):
                return None
            raise
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _pid(project_id: int | str) -> str:
    return urllib.parse.quote(str(project_id), safe="")


def _safe_rel(path: str) -> str:
    rel = str(path or "").replace("\\", "/").lstrip("/")
    if not rel or ".." in Path(rel).parts or ":" in rel:
        raise ValueError("unsafe or empty code path")
    return rel


def _short(commit: dict) -> str:
    return str(commit.get("short_id") or commit.get("id") or "")[:10]


def _date(commit: dict) -> str:
    value = str(commit.get("committed_date") or commit.get("created_at") or "")
    return value[:10]


class GitLabProject(CodeProject):
    """A read-only GitLab repository at one branch, tag or commit."""

    def __init__(self, client: GitLabClient, project_info: dict,
                 ref: str, commit_info: dict):
        root = str(project_info.get("web_url") or client.web_url)
        super().__init__(
            root=root,
            ref=str(ref or ""),
            is_git=False,
            git_root=None,
            commit=_short(commit_info),
            mode="gitlab",
            commit_date=_date(commit_info),
            commit_subject=str(commit_info.get("title") or ""),
            commit_author=str(commit_info.get("author_name") or ""),
            origin_url=root,
        )
        self.client = client
        self.project_id = project_info.get("id")
        self.project_path = str(project_info.get("path_with_namespace") or "")
        self.project_name = str(project_info.get("name") or self.project_path)
        self.web_url = root
        self.default_branch = str(
            project_info.get("default_branch") or self.ref or "main"
        )
        self.user = client.current_user()
        self._archive: bytes | None = None
        self._tar: tarfile.TarFile | None = None
        self._members: dict[str, tarfile.TarInfo] | None = None
        self._archive_error = ""
        self._archive_total = 0
        self._archive_truncated = False
        self._lock = threading.RLock()
        self._cached_chars = 0

    # -- descriptors -------------------------------------------------------

    @property
    def display_name(self) -> str:
        return f"{self.project_path or self.web_url} [{self.ref_label}]"

    @property
    def ref_label(self) -> str:
        return self.ref or self.default_branch or "default branch"

    def to_dict(self) -> dict:
        return {
            "connected": True,
            "mode": "gitlab",
            "root": self.web_url,
            "project": self.project_path,
            "project_id": self.project_id,
            "ref": self.ref,
            "ref_label": self.ref_label,
            "commit": self.commit,
            "commit_date": self.commit_date,
            "commit_subject": self.commit_subject,
            "commit_author": self.commit_author,
            "is_git": False,
            "error": self.error,
            "user": str(self.user.get("username") or self.client.username or ""),
            "archive_error": self._archive_error,
            "coverage": {
                "files": len(self._members or {}),
                "bytes": self._archive_total,
                "truncated": self._archive_truncated,
            },
        }

    # -- versions ----------------------------------------------------------

    def versions(self, limit: int = 250) -> list[CodeVersion]:
        if self._versions is not None:
            return list(self._versions[:limit])
        out: list[CodeVersion] = []
        seen: set[str] = set()

        def add(version: CodeVersion) -> None:
            key = version.ref or version.commit
            if key and key not in seen:
                seen.add(key)
                out.append(version)

        try:
            for row in self.client.branches(self.project_id):
                commit = row.get("commit") or {}
                name = str(row.get("name") or "")
                add(CodeVersion(
                    name,
                    f"branch {name}  ·  {_short(commit)}  ·  {_date(commit)}",
                    _short(commit), "branch", date=_date(commit),
                    subject=str(commit.get("title") or ""),
                    author=str(commit.get("author_name") or ""),
                ))
            for row in self.client.tags(self.project_id):
                commit = row.get("commit") or {}
                name = str(row.get("name") or "")
                add(CodeVersion(
                    name,
                    f"tag {name}  ·  {_short(commit)}  ·  {_date(commit)}",
                    _short(commit), "tag", date=_date(commit),
                    subject=str(commit.get("title") or ""),
                    author=str(commit.get("author_name") or ""),
                ))
            for row in self.client.commits(self.project_id, self.ref, limit=100):
                sha = str(row.get("id") or "")
                add(CodeVersion(
                    sha,
                    f"commit {_short(row)}  ·  {_date(row)}  —  "
                    f"{str(row.get('title') or '')[:70]}",
                    _short(row), "commit", date=_date(row),
                    subject=str(row.get("title") or ""),
                    author=str(row.get("author_name") or ""),
                ))
        except GitLabError:
            # The selected commit is still usable even if a listing endpoint is
            # blocked by a project access token.
            pass
        if self.ref:
            add(CodeVersion(
                self.ref, f"selected {self.ref_label}", self.commit, "commit",
                date=self.commit_date, subject=self.commit_subject,
                author=self.commit_author,
            ))
        self._versions = out
        return list(out[:limit])

    def with_ref(self, ref: str) -> "GitLabProject":
        """Read another version of the same project with the same token.

        The token never leaves the existing client, so comparing two code
        versions does not ask the user to paste credentials again.
        """
        selected = str(ref or "").strip() or self.default_branch
        commit_info = self.client.resolve_commit(
            self.project_id, selected, self.default_branch
        )
        info = {
            "id": self.project_id,
            "web_url": self.web_url,
            "path_with_namespace": self.project_path,
            "name": self.project_name,
            "default_branch": self.default_branch,
        }
        project = GitLabProject(self.client, info, selected, commit_info)
        project.user = self.user
        return project

    # -- snapshot / files --------------------------------------------------

    def _ensure_archive(self) -> None:
        with self._lock:
            if self._members is not None:
                return
            if self._archive_error:
                raise GitLabError(self._archive_error)
            try:
                data = self.client.archive(self.project_id, self.ref)
            except GitLabError as exc:
                self._archive_error = str(exc)
                raise
            try:
                tar = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
            except (tarfile.TarError, OSError) as exc:
                self._archive_error = f"could not read the GitLab archive: {exc}"
                raise GitLabError(self._archive_error) from exc
            members: dict[str, tarfile.TarInfo] = {}
            total = 0
            truncated = False
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                name = member.name.replace("\\", "/")
                # GitLab archives prepend "<project>-<sha>/".
                rel = name.split("/", 1)[1] if "/" in name else name
                if not _is_source(rel) or _skip_path(rel):
                    continue
                if Path(rel).suffix.lower() not in CODE_SUFFIXES:
                    continue
                if member.size > MAX_FILE_BYTES:
                    truncated = True
                    continue
                if len(members) >= MAX_ARCHIVE_FILES or total >= MAX_ARCHIVE_TOTAL_BYTES:
                    truncated = True
                    break
                members[rel] = member
                total += int(member.size or 0)
            self._archive = data
            self._tar = tar
            self._members = members
            self._archive_total = total
            self._archive_truncated = truncated

    def _tree_files(self, limit: int = MAX_TREE_FILES) -> list[str]:
        if self._files is None:
            self._files = self.client.tree(self.project_id, self.ref, limit=limit)
        return list(self._files[:limit])

    def list_files(self, limit: int = 5000) -> list[str]:
        with self._lock:
            try:
                self._ensure_archive()
                files = sorted(self._members or {})
            except GitLabError:
                files = self._tree_files(limit=max(limit, 1000))
            self._files = files
            return list(files[:limit])

    def read_file(self, path: str, max_chars: int = 200_000) -> str:
        rel = _safe_rel(path)
        if rel in self._cache:
            return self._cache[rel][:max_chars]
        text = ""
        try:
            with self._lock:
                self._ensure_archive()
                member = (self._members or {}).get(rel)
                if member is None:
                    raise FileNotFoundError(rel)
                extracted = self._tar.extractfile(member) if self._tar is not None else None
                if extracted is None:
                    raise FileNotFoundError(rel)
                text = extracted.read().decode("utf-8", "replace")
        except GitLabError:
            text = self.client.raw_file(self.project_id, self.ref, rel)
        if not text and rel not in (self._members or {}):
            raise FileNotFoundError(rel)
        if self._cached_chars + len(text) > MAX_CACHE_CHARS:
            self._cache.clear()
            self._cached_chars = 0
        self._cache[rel] = text
        self._cached_chars += len(text)
        return text[:max_chars]

    # -- search ------------------------------------------------------------

    def _search_api(self, query: str, limit: int, kind: str) -> list[CodeHit] | None:
        rows = self.client.search_blobs(self.project_id, query, self.ref, limit=limit)
        if rows is None:
            return None
        hits: list[CodeHit] = []
        for row in rows[:limit]:
            path = str(row.get("path") or row.get("filename") or "")
            if not path or Path(path).suffix.lower() not in CODE_SUFFIXES:
                continue
            text = str(row.get("data") or row.get("content") or "")
            line = int(row.get("startline") or 1)
            role, score = self._classify(path, text, kind)
            hits.append(CodeHit(path, line, text.strip()[:400], role, score))
        return hits

    def _search_tree_scan(self, query: str, regex: bool, limit: int,
                          kind: str) -> list[CodeHit]:
        pattern = None
        if regex:
            try:
                pattern = re.compile(query, re.IGNORECASE)
            except re.error:
                return []
        needle = query.lower()
        hits: list[CodeHit] = []
        files = self._tree_files(limit=MAX_TREE_FILES)
        # Files whose path names the event are most likely to contain its
        # trigger/inhibit logic; scan them first and then the rest.
        terms = tuple(t.lower() for t in self._kind_terms(kind))

        def rank(path: str) -> tuple[int, str]:
            low = path.lower()
            return (0 if any(term in low for term in terms) else 1, low)

        for rel in sorted(files, key=rank):
            try:
                text = self.read_file(rel)
            except (OSError, ValueError, GitLabError):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                matched = bool(pattern.search(line)) if pattern else needle in line.lower()
                if not matched:
                    continue
                role, score = self._classify(rel, line, kind)
                hits.append(CodeHit(rel, number, line.strip()[:400], role, score))
                if len(hits) >= limit:
                    return hits
        return hits

    @staticmethod
    def _kind_terms(kind: str) -> tuple[str, ...]:
        from .code_link import kind_terms
        return kind_terms(kind)

    def search(self, query: str, limit: int = 40, regex: bool = False,
               kind: str = "") -> list[CodeHit]:
        query = str(query or "").strip()
        if not query:
            return []
        limit = max(1, min(400, int(limit)))
        try:
            self._ensure_archive()
            files = self.list_files(limit=8000)
        except GitLabError:
            files = []
        if files:
            pattern = None
            if regex:
                try:
                    pattern = re.compile(query, re.IGNORECASE)
                except re.error:
                    return []
            needle = query.lower()
            hits: list[CodeHit] = []
            for rel in files:
                try:
                    text = self.read_file(rel)
                except (OSError, ValueError, GitLabError):
                    continue
                for number, line in enumerate(text.splitlines(), 1):
                    matched = bool(pattern.search(line)) if pattern else needle in line.lower()
                    if not matched:
                        continue
                    role, score = self._classify(rel, line, kind)
                    hits.append(CodeHit(rel, number, line.strip()[:400], role, score))
                    if len(hits) >= limit:
                        return hits
            return hits
        # Archive access can be blocked for a project access token.  The GitLab
        # search endpoint is then the least surprising fallback.
        if not regex:
            api_hits = self._search_api(query, limit, kind)
            if api_hits is not None:
                return api_hits[:limit]
        return self._search_tree_scan(query, regex, limit, kind)

    def evidence(self, kind: str, mf4=None, start: float | None = None,
                 end: float | None = None, limit: int = 10) -> dict:
        try:
            result = super().evidence(kind, mf4, start, end, limit)
        except GitLabError as exc:
            result = {
                "connected": True,
                "mode": "gitlab",
                "kind": str(kind or "").upper(),
                "root": self.web_url,
                "ref": self.ref_label,
                "commit": self.commit,
                "error": str(exc),
                "hits": [],
                "triggers": [],
                "inhibits": [],
                "signals": [],
                "conditions": [],
                "thresholds": [],
                "active_triggers": [],
                "active_inhibits": [],
                "verdict": f"GitLab read failed: {exc}",
            }
        result["mode"] = "gitlab"
        result["source"] = self.to_dict()
        result["coverage"] = {
            "files": len(self._members or {}),
            "bytes": self._archive_total,
            "truncated": self._archive_truncated,
        }
        if self._archive_error:
            result.setdefault("warnings", []).append(self._archive_error)
        return result


def connect_gitlab(base: str, token: str, project: str, ref: str = "",
                   username: str = "", timeout: float = 25.0) -> GitLabProject:
    """Connect to a GitLab project and resolve one read-only version.

    ``project`` may be a numeric project id, ``group/project`` or a project web
    URL.  ``ref`` may be a branch, tag, full hash or unique short hash.
    """
    client = GitLabClient(base, token, username=username, timeout=timeout)
    user = client.current_user()
    raw_project = str(project or "").strip()
    if not raw_project:
        raise GitLabError("choose or paste a GitLab project (group/project)")
    if raw_project.startswith(("http://", "https://")):
        parsed_project = urllib.parse.urlsplit(raw_project)
        raw_project = parsed_project.path.strip("/")
        base_path = urllib.parse.urlsplit(client.web_url).path.strip("/")
        if base_path and raw_project.startswith(base_path + "/"):
            raw_project = raw_project[len(base_path) + 1:]
        if raw_project.endswith(".git"):
            raw_project = raw_project[:-4]
        if "/-/" in raw_project:
            raw_project = raw_project.split("/-/", 1)[0]
    raw_project = raw_project.strip("/")
    if raw_project.endswith(".git"):
        raw_project = raw_project[:-4]
    if not raw_project:
        raise GitLabError("the project URL does not contain a project path")
    info = client.project(raw_project)
    project_id = info.get("id")
    default_branch = str(info.get("default_branch") or "main")
    selected = str(ref or "").strip() or default_branch
    commit_info = client.resolve_commit(project_id, selected, default_branch)
    # Verify repository read access before reporting success.  This is one
    # small tree request, not a clone.
    try:
        client.tree(project_id, selected, limit=1)
    except GitLabError as exc:
        if exc.status not in (403, 404):
            raise
        raise GitLabError(
            f"the token can see the project but cannot read its repository: {exc}"
        ) from exc
    project_obj = GitLabProject(client, info, selected, commit_info)
    project_obj.user = user
    # Preload the version list inside this worker.  The dropdown is then filled
    # from cache on the UI thread instead of issuing branch/tag/commit requests
    # while the window is repainting.
    try:
        project_obj.versions()
    except Exception:  # noqa: BLE001 - listing is optional; the ref still works
        pass
    return project_obj


def load_gitlab_prefs(settings) -> dict:
    """Read non-secret GitLab preferences.

    A token is never read from or written to settings; this function exists so
    the UI can remember only the server, username and project when the user
    explicitly opts in.
    """
    remember = bool(settings.value(GITLAB_SETTING_REMEMBER, False, type=bool))
    if not remember:
        for key in (
            GITLAB_SETTING_URL, GITLAB_SETTING_USER,
            GITLAB_SETTING_PROJECT, GITLAB_SETTING_REF,
        ):
            try:
                settings.remove(key)
            except Exception:  # noqa: BLE001
                pass
        try:
            settings.sync()
        except Exception:  # noqa: BLE001
            pass
        return {"url": "", "user": "", "project": "", "ref": "", "remember": False}
    raw_url = str(settings.value(GITLAB_SETTING_URL, "", type=str) or "")
    raw_project = str(settings.value(GITLAB_SETTING_PROJECT, "", type=str) or "")
    url = _prefs_url(raw_url)
    project = _prefs_project(raw_project)
    # Old builds or a hand-edited settings file might still contain credentials
    # in these values.  Remove them instead of loading them back into the UI.
    if url != raw_url:
        try:
            settings.setValue(GITLAB_SETTING_URL, url)
        except Exception:  # noqa: BLE001
            pass
    if project != raw_project:
        try:
            settings.setValue(GITLAB_SETTING_PROJECT, project)
        except Exception:  # noqa: BLE001
            pass
    try:
        settings.sync()
    except Exception:  # noqa: BLE001
        pass
    return {
        "url": url,
        "user": str(settings.value(GITLAB_SETTING_USER, "", type=str) or ""),
        "project": project,
        "ref": str(settings.value(GITLAB_SETTING_REF, "", type=str) or ""),
        "remember": True,
    }


def _prefs_url(value: str) -> str:
    """Keep only a credential-free server URL for QSettings."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    if parts.username or parts.password or parts.query or parts.fragment:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path.rstrip("/"), "", "")
    )


def _prefs_project(value: str) -> str:
    """Keep a project path or URL without any embedded credentials."""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith(("http://", "https://")):
        try:
            parts = urllib.parse.urlsplit(text)
        except ValueError:
            return ""
        if parts.username or parts.password or parts.query or parts.fragment:
            return ""
        if not parts.netloc:
            return ""
        return urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, parts.path, "", "")
        )
    return text


def save_gitlab_prefs(settings, url: str, user: str, project: str, ref: str,
                      remember: bool) -> None:
    """Save only non-secret GitLab preferences, and only with consent."""
    settings.setValue(GITLAB_SETTING_REMEMBER, bool(remember))
    if remember:
        settings.setValue(GITLAB_SETTING_URL, _prefs_url(url))
        settings.setValue(GITLAB_SETTING_USER, str(user or ""))
        settings.setValue(GITLAB_SETTING_PROJECT, _prefs_project(project))
        settings.setValue(GITLAB_SETTING_REF, str(ref or ""))
    else:
        for key in (
            GITLAB_SETTING_URL, GITLAB_SETTING_USER,
            GITLAB_SETTING_PROJECT, GITLAB_SETTING_REF,
        ):
            settings.remove(key)
    settings.sync()
