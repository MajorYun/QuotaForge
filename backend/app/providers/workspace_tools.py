"""Small, non-shell tool surface for compatible Chat Completions endpoints."""
import difflib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile

from ..secrets_store import redact
from ..services.worktree import normalize_allowed, path_allowed


def safe_path(path):
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise PermissionError
    if path.exists():
        info = path.stat()
        if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise PermissionError
        if not stat.S_ISDIR(info.st_mode) and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise PermissionError


class Workspace:
    def __init__(self, request):
        self.req = request
        root = Path(request.worktree_path)
        if not root.is_absolute() or not request.project_path or request.mode != "execute":
            raise PermissionError
        safe_path(root)
        self.root = root.resolve(strict=True)
        project = Path(request.project_path).resolve(strict=True)
        expected = project / ".quotaforge" / "worktrees" / f"task-{request.task_id}"
        if self.root != expected:
            raise PermissionError
        for ancestor in (expected.parent.parent, expected.parent, project / ".git", project / ".git" / "worktrees"):
            safe_path(ancestor)
        git = self.root / ".git"
        safe_path(git)
        if not git.is_file() or self.root == project or git.stat().st_size > 4096:
            raise PermissionError
        pointer = git.read_text("utf8").strip()
        meta = Path(pointer.removeprefix("gitdir: ")).resolve(strict=True)
        if not pointer.startswith("gitdir: ") or meta.parent != project / ".git" / "worktrees":
            raise PermissionError
        if Path((meta / "gitdir").read_text("utf8").strip()).resolve() != git:
            raise PermissionError
        self.paths = normalize_allowed(request.allowed_paths)
        self.scope = normalize_allowed(request.role_permissions.get("allowed_paths", []))
        self.original = {}
        self.calls = 0

    def grants(self):
        tools = set(self.req.role_allowed_tools)
        permissions = self.req.role_permissions
        names = set()
        if "read_files" in tools:
            names.update(["read_file", "diff"])
            if "run_tests" in tools and permissions.get("run_commands") is True:
                names.add("verify")
        if permissions.get("edit_files") is True and tools.intersection({"write_files", "write_docs", "write_tests", "write_assets"}):
            names.add("write_file")
        return names

    def schemas(self):
        result = []
        for name in sorted(self.grants()):
            fields = {"path": {"type": "string"}}
            if name == "write_file":
                fields["content"] = {"type": "string"}
            result.append({"type": "function", "function": {
                "name": name, "description": {
                    "read_file": "Read one scoped UTF-8 text file.",
                    "write_file": "Replace one scoped text file with the complete content.",
                    "diff": "Unified diff since the first write in this run.",
                    "verify": "Parse Python or JSON syntax only. No shell or code execution.",
                }[name],
                "parameters": {"type": "object", "properties": fields,
                               "required": list(fields), "additionalProperties": False}}})
        return result

    def call(self, name, args):
        self.calls += 1
        expected = {"path", "content"} if name == "write_file" else {"path"}
        if self.calls > 16 or name not in self.grants() or not isinstance(args, dict) or set(args) != expected:
            raise PermissionError
        rel = args["path"]
        if not isinstance(rel, str) or not 0 < len(rel) <= 220:
            raise PermissionError
        if not path_allowed(rel, self.paths) or (self.scope and not path_allowed(rel, self.scope)):
            raise PermissionError
        dest = self.root
        safe_path(dest)
        for part in rel.split("/"):
            if (not re.fullmatch(r"[\w-][\w. -]*", part) or part.endswith((".", " "))
                    or (os.path.isreserved(part) if hasattr(os.path, "isreserved") else PureWindowsPath(part).is_reserved())
                    or part.lower() in {"node_modules", "venv", "credentials", "secrets", "id_rsa", "id_ed25519"}):
                raise PermissionError
            dest /= part
            safe_path(dest)
        if not dest.resolve().is_relative_to(self.root) or dest.suffix.lower() not in {
            ".py", ".json", ".md", ".txt", ".ts", ".tsx", ".css", ".html", ".js", ".rs", ".go", ".java"
        }:
            raise PermissionError
        if dest.exists() and (not dest.is_file() or dest.stat().st_size > 32768):
            raise PermissionError
        old = dest.read_text("utf8") if dest.exists() else ""
        if name == "write_file":
            grants = set(self.req.role_allowed_tools)
            if not ("write_files" in grants
                    or "write_docs" in grants and dest.suffix.lower() in {".md", ".txt"}
                    or "write_tests" in grants and rel.startswith("tests/")
                    or "write_assets" in grants and rel.startswith("assets/") and dest.suffix.lower() in {".css", ".json"}):
                raise PermissionError
            content = args["content"]
            if not isinstance(content, str) or redact(content) != content or len(content.encode()) > 32768 or "\0" in content:
                raise PermissionError
            self.original.setdefault(rel, old)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
                tmp.write(content.encode())
            try:
                os.replace(tmp.name, dest)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
            return "written"
        if not dest.exists():
            return "not found"
        if name == "verify":
            try:
                if dest.suffix == ".py":
                    compile(old, rel, "exec", dont_inherit=True)
                elif dest.suffix == ".json":
                    json.loads(old)
                else:
                    raise PermissionError
            except (ValueError, SyntaxError, RecursionError):
                return "syntax failed"
            return "syntax passed"
        if name == "diff":
            old = "".join(difflib.unified_diff(self.original.get(rel, old).splitlines(True),
                                               old.splitlines(True), rel, rel))
        return redact(old)[:12000]
