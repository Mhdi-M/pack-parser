"""Connect a project source tree to the app and inspect AEB/FCW/LDW logic.

The connector never checks out, modifies or builds the user's repository.  It
reads files from the working tree or from a chosen git ref (branch, tag or
commit) with ``git show``/``git grep``.  That makes version selection safe and
non-destructive: the user can look at ``main``, a release tag or an old commit
while their checkout stays untouched.

The evidence is intentionally heuristic.  Source layouts differ between ADAS
projects, so the module finds the lines and identifiers that mention the event
kind and trigger/inhibit vocabulary, then maps identifiers onto the MF4 channel
names that are actually present in the loaded recording.  When it cannot map a
signal it says so instead of inventing a condition.
"""

from __future__ import annotations

import bisect
import math
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "CodeHit",
    "CodeProject",
    "CodeVersion",
    "connect_code",
    "kind_terms",
]

#: Files that are useful when looking for trigger/inhibit logic.
SOURCE_SUFFIXES = {
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx",
    ".py", ".java", ".kt", ".rs", ".go", ".ts", ".tsx", ".js", ".jsx",
    ".proto", ".json", ".yaml", ".yml", ".ini", ".cfg", ".toml",
    ".md", ".txt", ".sql", ".m", ".mm", ".cs", ".lua",
}

#: Trigger/inhibit evidence should come from code, not README prose or config.
CODE_SUFFIXES = {
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx",
    ".py", ".java", ".kt", ".rs", ".go", ".ts", ".tsx", ".js", ".jsx",
    ".proto", ".sql", ".m", ".mm", ".cs", ".lua",
}

SKIP_DIRS = {
    ".git", ".hg", ".svn", ".pytest_cache", "__pycache__", "node_modules",
    "build", "dist", "out", ".venv", "venv", "env", ".idea", ".vscode",
    "target", "cmake-build-debug", "cmake-build-release", ".cache",
}

KIND_TERMS = {
    "AEB": ("aeb", "autonomous emergency", "emergency brake", "emergency braking",
            "ebra", "autobrake", "auto brake", "aeb_flag"),
    "FCW": ("fcw", "forward collision", "collision warning", "collision_warning"),
    "LDW": ("ldw", "lane departure", "lane_departure", "lane departure warning"),
}

TRIGGER_WORDS = (
    "trigger", "trig", "activate", "activation", "active", "decision", "decide",
    "warn", "warning", "intervene", "intervention", "request", "req", "fire",
    "engage", "apply", "brake", "true", "return true",
)

INHIBIT_WORDS = (
    "inhibit", "inhibition", "suppress", "disable", "disabled", "block", "blocked",
    "prevent", "precondition", "not allowed", "not_allowed", "forbid", "forbidden",
    "override", "cancel", "cancelled", "canceled", "mask", "gate", "guard",
    "not active", "inactive", "reject", "abort", "hold", "limit", "return false",
)

#: Identifiers that are too common to be useful evidence.
NOISE_TOKENS = {
    "aeb", "fcw", "ldw", "true", "false", "null", "none", "void", "bool", "int",
    "float", "double", "char", "const", "static", "return", "if", "else", "for",
    "while", "switch", "case", "break", "continue", "struct", "class", "public",
    "private", "protected", "define", "include", "endif", "uint", "uint8",
    "uint16", "uint32", "uint64", "int8", "int16", "int32", "int64", "size_t",
    "constexpr", "auto", "this", "that", "with", "from", "where", "when",
    "trigger", "inhibit", "enable", "disable", "active", "status", "state",
    "value", "data", "signal", "input", "output", "result", "message", "frame",
}

#: Signal names that look like decision/trigger/inhibit channels.
SIGNAL_HINTS = (
    "aeb", "fcw", "ldw", "trigger", "inhibit", "enable", "disable", "decision",
    "warning", "intervention", "safety", "brake", "collision", "lane", "depart",
    "active", "state", "flag", "req", "request", "allow", "block", "suppress",
)

_IDENTIFIER = re.compile(r"\b[A-Za-z_][A-Za-z0-9_.:]{2,}\b")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_COMPARE = re.compile(r"(>=|<=|==|!=|>|<)\s*(-?\d+(?:\.\d+)?)")
_CODE_REF = re.compile(r"[A-Za-z0-9_./~^@{}\-]+")


def kind_terms(kind: str) -> tuple[str, ...]:
    return KIND_TERMS.get(str(kind or "").upper(), (str(kind or "").lower(),))


def _normalise(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _is_source(path: str) -> bool:
    suffix = Path(path).suffix.lower()
    return not suffix or suffix in SOURCE_SUFFIXES


def _skip_path(path: str) -> bool:
    return any(part in SKIP_DIRS for part in Path(path).parts)


@dataclass
class CodeVersion:
    """One selectable source version (working tree, branch, tag or commit)."""

    ref: str
    label: str
    commit: str = ""
    kind: str = "branch"

    def to_dict(self) -> dict:
        return {
            "ref": self.ref,
            "label": self.label,
            "commit": self.commit,
            "kind": self.kind,
        }


@dataclass
class CodeHit:
    """One source line that mentions an event or an inhibit/trigger word."""

    path: str
    line: int
    text: str
    role: str = "mention"
    score: int = 0

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "line": self.line,
            "text": self.text,
            "role": self.role,
            "score": self.score,
        }


@dataclass
class CodeProject:
    """A read-only view of a source tree at one git ref."""

    root: Path
    ref: str = ""
    is_git: bool = False
    git_root: Path | None = None
    commit: str = ""
    error: str = ""
    _versions: list[CodeVersion] | None = None
    _files: list[str] | None = None
    _cache: dict[str, str] = field(default_factory=dict)

    # -- construction -------------------------------------------------------

    @property
    def ref_label(self) -> str:
        if not self.ref:
            return "working tree"
        return self.ref

    @property
    def display_name(self) -> str:
        name = self.root.name or str(self.root)
        return f"{name} [{self.ref_label}]"

    def to_dict(self) -> dict:
        return {
            "connected": True,
            "root": str(self.root),
            "git_root": str(self.git_root) if self.git_root else "",
            "ref": self.ref,
            "ref_label": self.ref_label,
            "commit": self.commit,
            "is_git": self.is_git,
            "error": self.error,
        }

    def _git(self, *args: str, timeout: float = 25.0) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        env.setdefault("GIT_OPTIONAL_LOCKS", "0")
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        return subprocess.run(
            ["git", "-C", str(self.root), "--no-pager", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            **kwargs,
        )

    def _check_ref(self, ref: str) -> bool:
        if not ref:
            return True
        if not _CODE_REF.fullmatch(ref) or ref.startswith("-"):
            return False
        try:
            out = self._git("rev-parse", "--verify", f"{ref}^{{commit}}")
        except (OSError, subprocess.SubprocessError):
            return False
        return out.returncode == 0 and bool(out.stdout.strip())

    # -- versions -----------------------------------------------------------

    def versions(self, limit: int = 250) -> list[CodeVersion]:
        """Working tree plus the repository's branches and tags."""
        if self._versions is not None:
            return list(self._versions[:limit])
        out: list[CodeVersion] = [
            CodeVersion("", "Working tree (current files)", kind="working")
        ]
        if self.is_git:
            try:
                result = self._git(
                    "for-each-ref",
                    "--format=%(refname:short)\t%(objectname:short)\t%(subject)",
                    "refs/heads",
                    "refs/tags",
                    "refs/remotes",
                )
            except (OSError, subprocess.SubprocessError):
                result = None
            if result is not None and result.returncode == 0:
                seen = set()
                for raw in result.stdout.splitlines():
                    parts = raw.split("\t")
                    if len(parts) < 2:
                        continue
                    ref, commit = parts[0].strip(), parts[1].strip()
                    if not ref or ref in seen:
                        continue
                    seen.add(ref)
                    label = f"{ref}  ·  {commit}"
                    if len(parts) > 2 and parts[2].strip():
                        label += f"  —  {parts[2].strip()[:70]}"
                    out.append(CodeVersion(ref, label, commit, "branch"))
                if self.commit and "HEAD" not in seen:
                    out.append(CodeVersion(
                        "HEAD", f"HEAD  ·  {self.commit}", self.commit, "commit"
                    ))
        self._versions = out
        return list(out[:limit])

    # -- files --------------------------------------------------------------

    def list_files(self, limit: int = 5000) -> list[str]:
        if self._files is not None:
            return list(self._files[:limit])
        files: list[str] = []
        if self.is_git and self.ref:
            try:
                result = self._git("ls-tree", "-r", "--name-only", self.ref)
                if result.returncode == 0:
                    files = [line.strip() for line in result.stdout.splitlines()]
            except (OSError, subprocess.SubprocessError):
                files = []
        else:
            for base, dirs, names in os.walk(self.root):
                dirs[:] = sorted(
                    d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")
                )
                rel_base = Path(base).relative_to(self.root)
                for name in sorted(names):
                    rel = str(rel_base / name) if str(rel_base) != "." else name
                    files.append(rel)
                    if len(files) >= limit * 4:
                        break
                if len(files) >= limit * 4:
                    break
        files = [f for f in files if _is_source(f) and not _skip_path(f)]
        self._files = files
        return list(files[:limit])

    # -- reading ------------------------------------------------------------

    def read_file(self, path: str, max_chars: int = 200_000) -> str:
        """Read a repository-relative file at the selected ref."""
        rel = str(path or "").replace("\\", "/").lstrip("/")
        if not rel or ".." in Path(rel).parts or ":" in rel:
            raise ValueError("unsafe or empty code path")
        if rel in self._cache:
            return self._cache[rel][:max_chars]
        text = ""
        if self.is_git and self.ref:
            result = self._git("show", f"{self.ref}:{rel}")
            if result.returncode != 0:
                raise FileNotFoundError(result.stderr.strip() or rel)
            text = result.stdout
        else:
            target = (self.root / rel).resolve()
            if self.root.resolve() not in target.parents and target != self.root.resolve():
                raise ValueError("path escapes the repository")
            if not target.is_file():
                raise FileNotFoundError(rel)
            if target.stat().st_size > 2_500_000:
                raise ValueError("file is too large to read")
            text = target.read_text(encoding="utf-8", errors="replace")
        self._cache[rel] = text
        return text[:max_chars]

    # -- search -------------------------------------------------------------

    def _classify(self, path: str, text: str, kind: str = "") -> tuple[str, int]:
        lower = text.lower()
        score = 0
        role = "mention"
        if any(word in lower for word in INHIBIT_WORDS):
            role = "inhibit"
            score += 4
        elif any(word in lower for word in TRIGGER_WORDS):
            role = "trigger"
            score += 3
        wanted = str(kind or "").upper()
        if wanted and any(term in lower for term in kind_terms(wanted)):
            score += 3
        if any(term in path.lower() for term in ("aeb", "fcw", "ldw", "safety", "adas")):
            score += 2
        if any(token in lower for token in ("if ", "if(", "&&", "||", "return ")):
            score += 1
        return role, score

    def _search_working(self, query: str, regex: bool, limit: int,
                        kind: str) -> list[CodeHit]:
        pattern = None
        if regex:
            try:
                pattern = re.compile(query, re.IGNORECASE)
            except re.error:
                return []
        needle = query.lower()
        hits: list[CodeHit] = []
        for rel in self.list_files(limit=8000):
            try:
                text = self.read_file(rel)
            except (OSError, ValueError):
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

    def search(self, query: str, limit: int = 40, regex: bool = False,
               kind: str = "") -> list[CodeHit]:
        """Find source lines matching ``query`` at the selected version."""
        query = str(query or "").strip()
        if not query:
            return []
        limit = max(1, min(400, int(limit)))
        if not (self.is_git and self.ref):
            return self._search_working(query, regex, limit, kind)

        # git grep is much faster than reading every file.  ``-e`` keeps the
        # query from being parsed as an option; the ref is validated first.
        args = ["grep", "-n", "-I", "--full-name", "--no-color"]
        args.append("-E" if regex else "-F")
        args += ["-e", query, self.ref, "--"]
        try:
            result = self._git(*args)
        except (OSError, subprocess.SubprocessError):
            return []
        if result.returncode not in (0, 1):
            return []
        hits: list[CodeHit] = []
        prefix = self.ref + ":"
        for raw in result.stdout.splitlines():
            if not raw.startswith(prefix):
                continue
            rest = raw[len(prefix):]
            parts = rest.split(":", 2)
            if len(parts) != 3:
                continue
            rel, number, text = parts
            if not _is_source(rel) or _skip_path(rel):
                continue
            try:
                line_no = int(number)
            except ValueError:
                continue
            role, score = self._classify(rel, text, kind)
            hits.append(CodeHit(rel, line_no, text.strip()[:400], role, score))
            if len(hits) >= limit:
                break
        return hits

    # -- event evidence -----------------------------------------------------

    @staticmethod
    def _tokens(lines: list[str]) -> list[str]:
        out: list[str] = []
        seen = set()
        for line in lines:
            for token in _IDENTIFIER.findall(line):
                clean = token.strip(".:")
                lower = clean.lower()
                if len(clean) < 4 or lower in NOISE_TOKENS:
                    continue
                if not any(hint in lower for hint in SIGNAL_HINTS):
                    continue
                if lower in seen:
                    continue
                seen.add(lower)
                out.append(clean)
        return out

    @staticmethod
    def _threshold(text: str, token: str = "") -> dict | None:
        fragment = text
        if token:
            index = text.lower().find(token.lower())
            if index >= 0:
                fragment = text[max(0, index - 80): index + 120]
        match = _COMPARE.search(fragment)
        if not match:
            return None
        try:
            return {"op": match.group(1), "value": float(match.group(2))}
        except ValueError:
            return None

    @staticmethod
    def _compare(value: float, op: str, target: float) -> bool:
        return {
            ">": value > target,
            ">=": value >= target,
            "<": value < target,
            "<=": value <= target,
            "==": abs(value - target) <= 1e-9,
            "!=": abs(value - target) > 1e-9,
        }.get(op, False)

    @staticmethod
    def _series_summary(mf4, name: str, start: float | None,
                        end: float | None) -> dict:
        """Values at the window start plus min/max/active count in the window."""
        try:
            ts, samples = mf4.signal(name)
        except Exception as exc:  # noqa: BLE001
            return {"signal": name, "error": f"{type(exc).__name__}: {exc}"}
        if ts is None or samples is None or len(ts) == 0:
            return {"signal": name, "error": "no samples"}
        times = [float(v) for v in ts]
        at = start if start is not None else times[0]
        index = bisect.bisect_left(times, at)
        if index >= len(times):
            index = len(times) - 1
        if index > 0 and abs(times[index - 1] - at) <= abs(times[index] - at):
            index -= 1
        try:
            at_value = float(samples[index])
        except (TypeError, ValueError):
            at_value = None
        low = start if start is not None else times[0]
        high = end if end is not None else times[-1]
        first = bisect.bisect_left(times, low)
        last = bisect.bisect_right(times, high)
        values: list[float] = []
        for value in samples[first:last]:
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(number):
                values.append(number)
        active = sum(1 for value in values if abs(value) > 1e-9)
        return {
            "signal": name,
            "at_time": round(float(at), 3),
            "at_value": None if at_value is None else round(at_value, 4),
            "samples": len(values),
            "active_samples": active,
            "min": round(min(values), 4) if values else None,
            "max": round(max(values), 4) if values else None,
            "active": bool(active),
        }

    def _matched_signals(self, mf4, tokens: list[str], kind: str,
                         limit: int = 10) -> list[str]:
        if mf4 is None:
            return []
        try:
            names = list(mf4.signal_names())
        except Exception:  # noqa: BLE001
            return []
        token_norms = [(_normalise(token), token) for token in tokens if len(token) >= 4]
        kind_norms = [_normalise(term) for term in kind_terms(kind)]
        scored: list[tuple[int, str]] = []
        for name in names:
            low = name.lower()
            norm = _normalise(name)
            if not any(hint in low for hint in SIGNAL_HINTS):
                continue
            score = 0
            if any(term in norm for term in kind_norms):
                score += 3
            for token_norm, _ in token_norms:
                if token_norm and (token_norm in norm or norm.endswith(token_norm)):
                    score += 5
            if "inhibit" in low or "disable" in low or "block" in low:
                score += 2
            if "trigger" in low or "decision" in low or "intervention" in low:
                score += 2
            if score >= 3:
                scored.append((score, name))
        scored.sort(key=lambda item: (-item[0], item[1]))
        out: list[str] = []
        for _, name in scored:
            if name not in out:
                out.append(name)
            if len(out) >= limit:
                break
        return out

    def evidence(self, kind: str, mf4=None, start: float | None = None,
                 end: float | None = None, limit: int = 10) -> dict:
        """Return code references plus the matching MF4 signal comparison."""
        kind = str(kind or "").upper()
        term_pattern = "|".join(re.escape(term) for term in kind_terms(kind))
        hits = self.search(term_pattern, limit=limit * 4, regex=True, kind=kind)
        # A second pass catches inhibitors in files that do not repeat the
        # event name on the same line.
        inhibit_pattern = "|".join(re.escape(term) for term in INHIBIT_WORDS[:18])
        inhibit_hits = self.search(
            inhibit_pattern, limit=limit * 2, regex=True, kind=kind
        )
        merged: dict[tuple[str, int], CodeHit] = {}
        for hit in hits + inhibit_hits:
            key = (hit.path, hit.line)
            if key not in merged or hit.score > merged[key].score:
                merged[key] = hit
        ordered = [
            hit for hit in merged.values()
            if Path(hit.path).suffix.lower() in CODE_SUFFIXES
        ]
        ordered.sort(key=lambda h: (-h.score, h.path, h.line))
        ordered = ordered[:limit]
        triggers = [hit for hit in ordered if hit.role == "trigger"]
        inhibits = [hit for hit in ordered if hit.role == "inhibit"]
        if not triggers:
            triggers = [hit for hit in ordered if hit.role == "mention"][:3]

        tokens = self._tokens([hit.text for hit in ordered])
        matched = self._matched_signals(mf4, tokens, kind)
        comparisons: list[dict] = []
        for name in matched:
            summary = self._series_summary(mf4, name, start, end)
            low = name.lower()
            if any(word in low for word in ("inhibit", "disable", "block", "suppress")):
                summary["role"] = "inhibit"
            elif any(word in low for word in ("trigger", "decision", "intervention", "warning")):
                summary["role"] = "trigger"
            else:
                summary["role"] = "related"
            threshold = None
            for hit in ordered:
                if any(token.lower() in hit.text.lower() for token in tokens):
                    threshold = self._threshold(hit.text)
                    if threshold is not None:
                        break
            if threshold is not None:
                summary["threshold"] = threshold
                at_value = summary.get("at_value")
                if at_value is not None:
                    summary["condition_met"] = self._compare(
                        float(at_value), threshold["op"], threshold["value"]
                    )
            comparisons.append(summary)

        active_triggers = [
            item for item in comparisons
            if item.get("role") == "trigger" and item.get("active")
        ]
        active_inhibits = [
            item for item in comparisons
            if item.get("role") == "inhibit" and item.get("active")
        ]

        if not ordered:
            verdict = (
                f"No {kind} trigger/inhibit code references were found in "
                f"{self.display_name}."
            )
        elif mf4 is None:
            verdict = (
                f"Code mentions {kind} in {len({h.path for h in ordered})} file(s); "
                "load an MF4 to compare the matched signals."
            )
        elif not comparisons:
            verdict = (
                f"Code mentions {kind} in {len({h.path for h in ordered})} file(s), "
                "but no MF4 signal name could be matched to a code identifier."
            )
        elif active_inhibits and active_triggers:
            verdict = (
                f"Code-matched trigger signal(s) are active, but inhibitor signal(s) "
                f"are also active: {', '.join(item['signal'] for item in active_inhibits[:3])}."
            )
        elif active_inhibits:
            verdict = (
                "An inhibitor mapped from the code is active: "
                f"{', '.join(item['signal'] for item in active_inhibits[:3])}."
            )
        elif active_triggers:
            verdict = (
                "A trigger mapped from the code is active: "
                f"{', '.join(item['signal'] for item in active_triggers[:3])}."
            )
        else:
            verdict = (
                "Code-matched signals are present but none is active in this window; "
                "check the inhibition conditions in the code references."
            )

        return {
            "connected": True,
            "root": str(self.root),
            "ref": self.ref or "working tree",
            "commit": self.commit,
            "kind": kind,
            "files": sorted({hit.path for hit in ordered}),
            "hits": [hit.to_dict() for hit in ordered],
            "triggers": [hit.to_dict() for hit in triggers[:5]],
            "inhibits": [hit.to_dict() for hit in inhibits[:5]],
            "tokens": tokens[:30],
            "matched_signals": matched,
            "signals": comparisons,
            "active_triggers": [item["signal"] for item in active_triggers],
            "active_inhibits": [item["signal"] for item in active_inhibits],
            "verdict": verdict,
        }


def connect_code(root: str | os.PathLike, ref: str = "") -> CodeProject:
    """Open a source tree at ``ref`` without changing the checkout.

    ``ref`` may be empty (working tree), a branch, a tag or a commit.  Invalid
    refs raise :class:`ValueError` so the UI can show a useful message.
    """
    path = Path(str(root)).expanduser()
    if not path.is_dir():
        raise ValueError(f"source folder does not exist: {path}")
    project = CodeProject(root=path.resolve(), ref=str(ref or "").strip())
    try:
        inside = project._git("rev-parse", "--is-inside-work-tree")
    except (OSError, subprocess.SubprocessError):
        inside = None
    if inside is not None and inside.returncode == 0 and inside.stdout.strip() == "true":
        project.is_git = True
        try:
            top = project._git("rev-parse", "--show-toplevel")
            if top.returncode == 0 and top.stdout.strip():
                project.git_root = Path(top.stdout.strip())
                # git paths are relative to the repository root, not to a
                # sub-folder the user may have selected.
                project.root = project.git_root
        except (OSError, subprocess.SubprocessError):
            project.git_root = project.root
    if project.ref:
        if not project.is_git:
            raise ValueError("that folder is not a git repository; choose the working tree")
        if not project._check_ref(project.ref):
            raise ValueError(f"unknown git version: {project.ref}")
    try:
        if project.is_git:
            target = project.ref or "HEAD"
            commit = project._git("rev-parse", "--short", target)
            project.commit = commit.stdout.strip() if commit.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        project.commit = ""
    return project
