"""Workspace AST symbol, file:line citation, and dependency slopsquatting verifier."""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import stat
import sys
import tomllib
from pathlib import Path
from typing import Any

from claimproof.extractor import ClaimExtractor, pair_file_refs_and_symbols
from claimproof.models import DependencyFinding, SymbolFinding, WorkspaceAuditReport

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)

POPULAR_PYPI: tuple[str, ...] = (
    "aiohttp",
    "anthropic",
    "anyio",
    "attrs",
    "beautifulsoup4",
    "black",
    "boto3",
    "certifi",
    "charset-normalizer",
    "chromadb",
    "click",
    "cryptography",
    "django",
    "fastapi",
    "flask",
    "google-genai",
    "gradio",
    "httpx",
    "huggingface-hub",
    "idna",
    "jinja2",
    "langchain",
    "lxml",
    "matplotlib",
    "mypy",
    "numpy",
    "openai",
    "orjson",
    "packaging",
    "pandas",
    "pillow",
    "playwright",
    "pydantic",
    "pyjwt",
    "pymupdf",
    "pytest",
    "python-dateutil",
    "python-dotenv",
    "pyyaml",
    "redis",
    "requests",
    "rich",
    "ruff",
    "scikit-learn",
    "scipy",
    "sentencepiece",
    "setuptools",
    "sqlalchemy",
    "starlette",
    "streamlit",
    "tenacity",
    "tiktoken",
    "torch",
    "tqdm",
    "transformers",
    "typer",
    "typing-extensions",
    "urllib3",
    "uvicorn",
    "wheel",
)

POPULAR_NPM: tuple[str, ...] = (
    "@anthropic-ai/sdk",
    "@modelcontextprotocol/sdk",
    "axios",
    "chalk",
    "commander",
    "dotenv",
    "esbuild",
    "eslint",
    "express",
    "fastify",
    "jest",
    "lodash",
    "next",
    "openai",
    "playwright",
    "prettier",
    "prisma",
    "react",
    "react-dom",
    "tailwindcss",
    "typescript",
    "uuid",
    "vite",
    "vitest",
    "zod",
)

POPULAR_GO: tuple[str, ...] = (
    "github.com/gin-gonic/gin",
    "github.com/gofiber/fiber",
    "github.com/google/uuid",
    "github.com/gorilla/mux",
    "github.com/joho/godotenv",
    "github.com/labstack/echo",
    "github.com/spf13/cobra",
    "github.com/spf13/viper",
    "github.com/stretchr/testify",
    "go.uber.org/zap",
    "golang.org/x/sync",
    "google.golang.org/grpc",
)

PYTHON_IMPORT_TO_DIST: dict[str, str] = {
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "fitz": "pymupdf",
    "google": "google-genai",
    "huggingface_hub": "huggingface-hub",
    "jwt": "pyjwt",
    "pil": "pillow",
    "sklearn": "scikit-learn",
    "yaml": "pyyaml",
}

NODE_BUILTINS: frozenset[str] = frozenset(
    {
        "assert",
        "async_hooks",
        "buffer",
        "child_process",
        "cluster",
        "console",
        "constants",
        "crypto",
        "dgram",
        "diagnostics_channel",
        "dns",
        "domain",
        "events",
        "fs",
        "http",
        "http2",
        "https",
        "inspector",
        "module",
        "net",
        "os",
        "path",
        "perf_hooks",
        "process",
        "punycode",
        "querystring",
        "readline",
        "repl",
        "stream",
        "string_decoder",
        "sys",
        "test",
        "timers",
        "tls",
        "trace_events",
        "tty",
        "url",
        "util",
        "v8",
        "vm",
        "wasi",
        "worker_threads",
        "zlib",
    }
)

_TS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\("
)
_TS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)"
)
_TS_IFACE_RE = re.compile(
    r"^\s*(?:export\s+)?(?:interface|type)\s+([A-Za-z_$][A-Za-z0-9_$]*)\b"
)
_TS_CONST_FN_RE = re.compile(
    r"^\s*(?:export\s+)?const\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>"
)
_TS_IMPORT_FROM_RE = re.compile(r"""import\s+[^;]*?\s+from\s+["']([^"']+)["']""")
_TS_IMPORT_BARE_RE = re.compile(r"""import\s+["']([^"']+)["']""")
_TS_REQUIRE_RE = re.compile(r"""require\(\s*["']([^"']+)["']\s*\)""")

_GO_FUNC_RE = re.compile(
    r"^\s*func\s+(?:\(\s*[A-Za-z_][A-Za-z0-9_]*\s+\*?([A-Za-z_][A-Za-z0-9_]*)\s*\)\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\("
)
_GO_TYPE_RE = re.compile(r"^\s*type\s+([A-Za-z_][A-Za-z0-9_]*)\s+(?:struct|interface)\b")
_GO_IMPORT_SINGLE_RE = re.compile(r'^\s*import\s+(?:[A-Za-z_.][A-Za-z0-9_]*\s+)?"([^"]+)"')
_GO_IMPORT_ITEM_RE = re.compile(r'^\s*(?:[A-Za-z_.][A-Za-z0-9_]*\s+)?"([^"]+)"')

_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)")


def levenshtein_distance(a: str, b: str) -> int:
    """Compute Levenshtein edit distance between two strings."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        curr = [i]
        for j, ch_b in enumerate(b, start=1):
            cost = 0 if ch_a == ch_b else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _normalize_py_pkg(name: str) -> str:
    return name.strip().lower().replace("_", "-")


def _normalize_npm_pkg(spec: str) -> str:
    if spec.startswith("@"):
        parts = spec.split("/")
        return "/".join(parts[:2]) if len(parts) >= 2 else spec
    return spec.split("/", 1)[0]


def _is_symlink_or_reparse(path: Path) -> bool:
    try:
        if os.path.islink(path):
            return True
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if getattr(st, "st_reparse_tag", 0):
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(getattr(st, "st_file_attributes", 0) & reparse_flag)


def _match_slopsquat(pkg: str, popular: tuple[str, ...]) -> tuple[str, int] | None:
    norm = pkg.lower()
    if norm in popular:
        return None
    best: tuple[str, int] | None = None
    for cand in popular:
        max_len = max(len(norm), len(cand))
        if abs(len(norm) - len(cand)) > 2:
            continue
        dist = levenshtein_distance(norm, cand)
        if dist == 0:
            return None
        threshold = 2 if max_len >= 6 else (1 if max_len >= 4 else 0)
        if 1 <= dist <= threshold and (best is None or dist < best[1]):
            best = (cand, dist)
    return best


class WorkspaceASTVerifier:
    """Securely indexes Python/TS/Go AST symbols, validates file:line refs, and checks deps."""

    def __init__(
        self,
        workspace_root: str | Path,
        *,
        max_file_bytes: int = 2 * 1024 * 1024,
        max_files: int = 5000,
    ) -> None:
        raw_root = Path(workspace_root)
        if not raw_root.exists() or not raw_root.is_dir():
            raise FileNotFoundError(f"Workspace root not found: {workspace_root}")
        if _is_symlink_or_reparse(raw_root):
            raise PermissionError(f"Workspace root cannot be a symlink/reparse point: {workspace_root}")
        self.workspace_root = raw_root
        self.root_resolved = Path(os.path.realpath(raw_root))
        self.max_file_bytes = max(1, int(max_file_bytes))
        self.max_files = max(1, int(max_files))
        self._indexed = False
        self._symbols: dict[str, list[dict[str, Any]]] = {}
        self._line_counts: dict[str, int] = {}
        self._imports: list[tuple[str, str, int, str]] = []  # (ecosystem, pkg, line, rel_file)
        self._local_py_modules: set[str] = set()
        self._language_counts: dict[str, int] = {}
        self._files_scanned = 0
        self._files_skipped = 0
        self._security_warnings: list[str] = []

    def _check_path_safety(self, raw_path: str) -> tuple[str, Path | None]:
        """Validate path containment and reject symlinks/reparse points before opening."""
        if not raw_path or "\x00" in raw_path:
            return ("PATH_ESCAPE", None)
        cand = Path(raw_path)
        joined = cand if cand.is_absolute() else (self.root_resolved / cand)

        # Syntactic normalization check first to distinguish '..' escapes from symlinks
        syntactic = Path(os.path.abspath(joined))
        if not syntactic.is_relative_to(self.root_resolved):
            return ("PATH_ESCAPE", None)

        # Walk intermediate components inside root_resolved for symlinks/reparse points
        rel_parts = syntactic.relative_to(self.root_resolved).parts
        cur = self.root_resolved
        for part in rel_parts:
            cur = cur / part
            if (cur.exists() or os.path.islink(cur)) and _is_symlink_or_reparse(cur):
                return ("SYMLINK_REJECTED", None)

        real = Path(os.path.realpath(joined))
        if not real.is_relative_to(self.root_resolved):
            return ("PATH_ESCAPE", None)
        return ("OK", real)

    def _walk_and_index(self) -> None:
        if self._indexed:
            return
        self._indexed = True
        self._symbols.clear()
        self._line_counts.clear()
        self._imports.clear()
        self._local_py_modules.clear()
        self._language_counts.clear()
        self._files_scanned = 0
        self._files_skipped = 0
        self._security_warnings.clear()

        for root, dirs, files in os.walk(self.root_resolved, topdown=True, followlinks=False):
            root_path = Path(root)
            safe_dirs: list[str] = []
            for d in sorted(dirs):
                if d in IGNORED_DIRS:
                    continue
                sub = root_path / d
                if _is_symlink_or_reparse(sub):
                    self._files_skipped += 1
                    self._security_warnings.append(f"Skipped symlink/reparse directory: {sub.name}")
                    continue
                if not Path(os.path.realpath(sub)).is_relative_to(self.root_resolved):
                    self._files_skipped += 1
                    self._security_warnings.append(f"Skipped escaping directory: {sub.name}")
                    continue
                safe_dirs.append(d)
            dirs[:] = safe_dirs

            for fname in sorted(files):
                if self._files_scanned >= self.max_files:
                    self._files_skipped += 1
                    continue
                fpath = root_path / fname
                if _is_symlink_or_reparse(fpath):
                    self._files_skipped += 1
                    self._security_warnings.append(f"Skipped symlink/reparse file: {fname}")
                    continue
                real_f = Path(os.path.realpath(fpath))
                if not real_f.is_relative_to(self.root_resolved):
                    self._files_skipped += 1
                    continue
                try:
                    st = real_f.lstat()
                except OSError:
                    self._files_skipped += 1
                    continue
                if st.st_size > self.max_file_bytes:
                    self._files_skipped += 1
                    rel_skip = real_f.relative_to(self.root_resolved).as_posix()
                    self._security_warnings.append(
                        f"Skipped oversized file ({st.st_size} bytes > {self.max_file_bytes}): {rel_skip}"
                    )
                    continue

                rel = real_f.relative_to(self.root_resolved).as_posix()
                suffix = real_f.suffix.lower()
                if suffix in {".py", ".pyi"}:
                    self._index_python(real_f, rel)
                    self._files_scanned += 1
                elif suffix in {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}:
                    self._index_ts_js(real_f, rel)
                    self._files_scanned += 1
                elif suffix == ".go":
                    self._index_go(real_f, rel)
                    self._files_scanned += 1

    def _record_symbol(self, rel: str, name: str, kind: str, line: int, end_line: int) -> None:
        self._symbols.setdefault(rel, []).append(
            {
                "name": name,
                "kind": kind,
                "line": line,
                "end_line": end_line,
            }
        )

    def _index_python(self, path: Path, rel: str) -> None:
        self._language_counts["python"] = self._language_counts.get("python", 0) + 1
        stem = path.stem
        if stem != "__init__":
            self._local_py_modules.add(stem)
        if path.name == "__init__.py":
            self._local_py_modules.add(path.parent.name)
        for part in Path(rel).parts[:-1]:
            if part not in {"src", "lib", "app", "tests"}:
                self._local_py_modules.add(part)

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        self._line_counts[rel] = max(1, len(text.splitlines()))
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError:
            return

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._record_symbol(
                    rel, node.name, "function", node.lineno, node.end_lineno or node.lineno
                )
            elif isinstance(node, ast.ClassDef):
                self._record_symbol(
                    rel, node.name, "class", node.lineno, node.end_lineno or node.lineno
                )
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        end_ln = child.end_lineno or child.lineno
                        self._record_symbol(rel, f"{node.name}.{child.name}", "method", child.lineno, end_ln)
                        self._record_symbol(rel, child.name, "method", child.lineno, end_ln)

        for walk_node in ast.walk(tree):
            if isinstance(walk_node, ast.Import):
                for alias in walk_node.names:
                    top = alias.name.split(".", 1)[0]
                    self._imports.append(("python", top, walk_node.lineno, rel))
            elif (
                isinstance(walk_node, ast.ImportFrom)
                and walk_node.level == 0
                and walk_node.module
            ):
                top = walk_node.module.split(".", 1)[0]
                self._imports.append(("python", top, walk_node.lineno, rel))

    def _index_ts_js(self, path: Path, rel: str) -> None:
        lang = "typescript" if path.suffix.lower() in {".ts", ".tsx"} else "javascript"
        self._language_counts[lang] = self._language_counts.get(lang, 0) + 1
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        lines = text.splitlines()
        self._line_counts[rel] = max(1, len(lines))

        for lineno, line in enumerate(lines, start=1):
            for pat, kind in (
                (_TS_FUNC_RE, "function"),
                (_TS_CLASS_RE, "class"),
                (_TS_IFACE_RE, "type"),
                (_TS_CONST_FN_RE, "function"),
            ):
                m = pat.match(line)
                if m:
                    self._record_symbol(rel, m.group(1), kind, lineno, lineno)
                    break

            for imp_pat in (_TS_IMPORT_FROM_RE, _TS_IMPORT_BARE_RE, _TS_REQUIRE_RE):
                for im in imp_pat.finditer(line):
                    spec = im.group(1).strip()
                    if not spec or spec.startswith((".", "/", "node:")):
                        continue
                    pkg = _normalize_npm_pkg(spec)
                    if pkg not in NODE_BUILTINS:
                        self._imports.append(("node", pkg, lineno, rel))

    def _index_go(self, path: Path, rel: str) -> None:
        self._language_counts["go"] = self._language_counts.get("go", 0) + 1
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        lines = text.splitlines()
        self._line_counts[rel] = max(1, len(lines))

        in_import_block = False
        for lineno, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith("import ("):
                in_import_block = True
                continue
            if in_import_block:
                if stripped.startswith(")"):
                    in_import_block = False
                    continue
                m_item = _GO_IMPORT_ITEM_RE.match(line)
                if m_item:
                    pkg = m_item.group(1)
                    if "." in pkg.split("/", 1)[0]:
                        self._imports.append(("go", pkg, lineno, rel))
                continue

            m_single = _GO_IMPORT_SINGLE_RE.match(line)
            if m_single:
                pkg = m_single.group(1)
                if "." in pkg.split("/", 1)[0]:
                    self._imports.append(("go", pkg, lineno, rel))
                continue

            m_fn = _GO_FUNC_RE.match(line)
            if m_fn:
                recv, fn_name = m_fn.group(1), m_fn.group(2)
                if recv:
                    self._record_symbol(rel, f"{recv}.{fn_name}", "method", lineno, lineno)
                self._record_symbol(rel, fn_name, "function", lineno, lineno)
                continue

            m_ty = _GO_TYPE_RE.match(line)
            if m_ty:
                self._record_symbol(rel, m_ty.group(1), "type", lineno, lineno)

    def index_symbols(self) -> dict[str, list[dict[str, Any]]]:
        self._walk_and_index()
        return {k: list(v) for k, v in self._symbols.items()}

    def _read_declared_manifests(self) -> tuple[dict[str, dict[str, tuple[str, int]]], list[str]]:
        """Parse pyproject.toml, requirements.txt, package.json, and go.mod safely."""
        declared: dict[str, dict[str, tuple[str, int]]] = {"python": {}, "node": {}, "go": {}}
        warnings: list[str] = []

        # pyproject.toml
        status, pp_path = self._check_path_safety("pyproject.toml")
        if status == "OK" and pp_path is not None and pp_path.is_file():
            try:
                data = tomllib.loads(pp_path.read_text(encoding="utf-8", errors="replace"))
                proj = data.get("project") or {}
                raw_deps: list[str] = []
                if isinstance(proj.get("dependencies"), list):
                    raw_deps.extend(str(d) for d in proj["dependencies"])
                opt = proj.get("optional-dependencies") or {}
                if isinstance(opt, dict):
                    for grp in opt.values():
                        if isinstance(grp, list):
                            raw_deps.extend(str(d) for d in grp)
                for dep in raw_deps:
                    m = _REQ_NAME_RE.match(dep)
                    if m:
                        norm = _normalize_py_pkg(m.group(1))
                        declared["python"][norm] = ("pyproject.toml", 1)
                poetry_deps = ((data.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}
                if isinstance(poetry_deps, dict):
                    for pkg_name in poetry_deps:
                        norm = _normalize_py_pkg(str(pkg_name))
                        if norm != "python":
                            declared["python"][norm] = ("pyproject.toml", 1)
            except (OSError, tomllib.TOMLDecodeError) as exc:
                warnings.append(f"Failed parsing pyproject.toml: {exc}")

        # requirements.txt
        status, req_path = self._check_path_safety("requirements.txt")
        if status == "OK" and req_path is not None and req_path.is_file():
            try:
                for lineno, line in enumerate(
                    req_path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
                ):
                    clean = line.split("#", 1)[0].strip()
                    if not clean or clean.startswith("-"):
                        continue
                    m = _REQ_NAME_RE.match(clean)
                    if m:
                        declared["python"][_normalize_py_pkg(m.group(1))] = ("requirements.txt", lineno)
            except OSError as exc:
                warnings.append(f"Failed reading requirements.txt: {exc}")

        # package.json
        status, pkg_path = self._check_path_safety("package.json")
        if status == "OK" and pkg_path is not None and pkg_path.is_file():
            try:
                pkg_json = json.loads(pkg_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(pkg_json, dict):
                    for sec in (
                        "dependencies",
                        "devDependencies",
                        "peerDependencies",
                        "optionalDependencies",
                    ):
                        sec_val = pkg_json.get(sec)
                        if isinstance(sec_val, dict):
                            for name in sec_val:
                                declared["node"][str(name).lower()] = ("package.json", 1)
            except (OSError, json.JSONDecodeError) as exc:
                warnings.append(f"Failed parsing package.json: {exc}")

        # go.mod
        status, gomod_path = self._check_path_safety("go.mod")
        if status == "OK" and gomod_path is not None and gomod_path.is_file():
            try:
                in_req = False
                for lineno, line in enumerate(
                    gomod_path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
                ):
                    stripped = line.split("//", 1)[0].strip()
                    if stripped.startswith("require ("):
                        in_req = True
                        continue
                    if in_req:
                        if stripped.startswith(")"):
                            in_req = False
                            continue
                        if stripped:
                            mod = stripped.split()[0]
                            declared["go"][mod] = ("go.mod", lineno)
                    elif stripped.startswith("require "):
                        parts = stripped.split()
                        if len(parts) >= 2:
                            declared["go"][parts[1]] = ("go.mod", lineno)
            except OSError as exc:
                warnings.append(f"Failed reading go.mod: {exc}")

        return declared, warnings

    def _audit_dependencies(self) -> list[DependencyFinding]:
        self._walk_and_index()
        declared, manifest_warnings = self._read_declared_manifests()
        self._security_warnings.extend(manifest_warnings)

        findings: list[DependencyFinding] = []
        seen_keys: set[tuple[str, str, str]] = set()

        popular_by_eco = {
            "python": POPULAR_PYPI,
            "node": POPULAR_NPM,
            "go": POPULAR_GO,
        }

        # 1. Check declared manifest items for slopsquatting
        for eco, pkgs in declared.items():
            pop = popular_by_eco[eco]
            for pkg, (manifest_file, lineno) in sorted(pkgs.items()):
                match = _match_slopsquat(pkg, pop)
                if match is not None:
                    similar_to, dist = match
                    key = (eco, pkg, manifest_file)
                    seen_keys.add(key)
                    findings.append(
                        DependencyFinding(
                            package=pkg,
                            ecosystem=eco,
                            file=manifest_file,
                            line=lineno,
                            status="SLOPSQUAT_SUSPECT",
                            detail=(
                                f"Manifest dependency '{pkg}' is edit-distance {dist} from popular "
                                f"{eco} package '{similar_to}'."
                            ),
                            similar_to=similar_to,
                            edit_distance=dist,
                        )
                    )

        # 2. Check source imports against stdlib, local modules, manifests, and slopsquatting
        stdlib_py = sys.stdlib_module_names
        for eco, raw_pkg, lineno, rel_file in self._imports:
            if eco == "python":
                if raw_pkg in stdlib_py or raw_pkg in self._local_py_modules:
                    continue
                norm = PYTHON_IMPORT_TO_DIST.get(raw_pkg.lower(), _normalize_py_pkg(raw_pkg))
                is_declared = norm in declared["python"] or _normalize_py_pkg(raw_pkg) in declared["python"]
                pop = POPULAR_PYPI
                check_name = norm
            elif eco == "node":
                check_name = raw_pkg.lower()
                is_declared = check_name in declared["node"]
                pop = POPULAR_NPM
            else:
                check_name = raw_pkg
                is_declared = any(
                    check_name == mod or check_name.startswith(mod + "/")
                    for mod in declared["go"]
                )
                pop = POPULAR_GO

            key = (eco, check_name, rel_file)
            if key in seen_keys:
                continue

            match = _match_slopsquat(check_name, pop)
            if match is not None:
                similar_to, dist = match
                seen_keys.add(key)
                findings.append(
                    DependencyFinding(
                        package=check_name,
                        ecosystem=eco,
                        file=rel_file,
                        line=lineno,
                        status="SLOPSQUAT_SUSPECT",
                        detail=(
                            f"Imported package '{check_name}' is edit-distance {dist} from popular "
                            f"{eco} package '{similar_to}'."
                        ),
                        similar_to=similar_to,
                        edit_distance=dist,
                    )
                )
            elif not is_declared:
                seen_keys.add(key)
                findings.append(
                    DependencyFinding(
                        package=check_name,
                        ecosystem=eco,
                        file=rel_file,
                        line=lineno,
                        status="UNDECLARED_IMPORT",
                        detail=f"Imported {eco} package '{check_name}' is missing from workspace manifest.",
                    )
                )

        return findings

    def verify_citation(
        self,
        file_path: str,
        line: int | None = None,
        symbol: str | None = None,
    ) -> SymbolFinding:
        self._walk_and_index()
        safety, safe_path = self._check_path_safety(file_path)
        if safety == "PATH_ESCAPE":
            return SymbolFinding(
                file=file_path,
                line=line,
                symbol=symbol,
                status="PATH_ESCAPE",
                detail=f"Path '{file_path}' escapes workspace root.",
            )
        if safety == "SYMLINK_REJECTED":
            return SymbolFinding(
                file=file_path,
                line=line,
                symbol=symbol,
                status="SYMLINK_REJECTED",
                detail=f"Path '{file_path}' traverses or targets a symlink/reparse point.",
            )
        assert safe_path is not None
        if not safe_path.exists() or not safe_path.is_file():
            return SymbolFinding(
                file=file_path,
                line=line,
                symbol=symbol,
                status="MISSING_FILE",
                detail=f"Cited file '{file_path}' does not exist in workspace.",
            )

        rel = safe_path.relative_to(self.root_resolved).as_posix()
        total_lines = self._line_counts.get(rel)
        if total_lines is None:
            try:
                if safe_path.stat().st_size > self.max_file_bytes:
                    return SymbolFinding(
                        file=rel,
                        line=line,
                        symbol=symbol,
                        status="MISSING_FILE",
                        detail=f"Cited file '{rel}' exceeds max_file_bytes ({self.max_file_bytes}).",
                    )
                total_lines = max(
                    1, len(safe_path.read_text(encoding="utf-8", errors="replace").splitlines())
                )
                self._line_counts[rel] = total_lines
            except OSError:
                return SymbolFinding(
                    file=rel,
                    line=line,
                    symbol=symbol,
                    status="MISSING_FILE",
                    detail=f"Unable to read cited file '{rel}'.",
                )

        if line is not None and (line < 1 or line > total_lines):
            return SymbolFinding(
                file=rel,
                line=line,
                symbol=symbol,
                status="LINE_OUT_OF_RANGE",
                detail=f"Line {line} out of range for '{rel}' (1..{total_lines}).",
            )

        if symbol:
            file_syms = self._symbols.get(rel, [])
            matching = [s for s in file_syms if s["name"] == symbol]
            if not matching:
                all_names = sorted({str(s["name"]) for s in file_syms})
                candidates = difflib.get_close_matches(symbol, all_names, n=3, cutoff=0.5)
                return SymbolFinding(
                    file=rel,
                    line=line,
                    symbol=symbol,
                    status="PHANTOM_SYMBOL",
                    detail=f"Symbol '{symbol}' not found in '{rel}'.",
                    candidates=candidates,
                )
            if line is not None:
                near = any(
                    (s["line"] - 3) <= line <= (s["end_line"] + 3) for s in matching
                )
                if not near:
                    expected = matching[0]["line"]
                    return SymbolFinding(
                        file=rel,
                        line=line,
                        symbol=symbol,
                        status="VERIFIED",
                        detail=(
                            f"Symbol '{symbol}' verified in '{rel}' at line {expected} "
                            f"(cited near line {line})."
                        ),
                    )
            return SymbolFinding(
                file=rel,
                line=line,
                symbol=symbol,
                status="VERIFIED",
                detail=f"Verified symbol '{symbol}' in '{rel}'.",
            )

        return SymbolFinding(
            file=rel,
            line=line,
            symbol=None,
            status="VERIFIED",
            detail=f"Verified file '{rel}'" + (f" at line {line}." if line is not None else "."),
        )

    def audit(
        self,
        citations: list[dict[str, Any]] | None = None,
        text: str | None = None,
    ) -> WorkspaceAuditReport:
        self._walk_and_index()
        citation_findings: list[SymbolFinding] = []
        seen_cites: set[tuple[str, int | None, str | None]] = set()

        for cite in citations or []:
            fpath = str(cite.get("file") or cite.get("path") or "").strip()
            if not fpath:
                continue
            raw_line = cite.get("line")
            line_no = int(raw_line) if raw_line is not None else None
            sym = str(cite["symbol"]).strip() if cite.get("symbol") else None
            key = (fpath, line_no, sym)
            if key not in seen_cites:
                seen_cites.add(key)
                citation_findings.append(self.verify_citation(fpath, line=line_no, symbol=sym))

        if text:
            claims = ClaimExtractor().extract(text)
            for claim in claims:
                for fpath, line_no, sym in pair_file_refs_and_symbols(claim.text):
                    key = (fpath, line_no, sym)
                    if key not in seen_cites:
                        seen_cites.add(key)
                        citation_findings.append(
                            self.verify_citation(fpath, line=line_no, symbol=sym)
                        )

        dep_findings = self._audit_dependencies()
        total_symbols = sum(len(v) for v in self._symbols.values())
        summary = {
            "verified_citations": sum(1 for f in citation_findings if f.status == "VERIFIED"),
            "broken_citations": sum(1 for f in citation_findings if f.status != "VERIFIED"),
            "undeclared_imports": sum(1 for d in dep_findings if d.status == "UNDECLARED_IMPORT"),
            "slopsquat_suspects": sum(1 for d in dep_findings if d.status == "SLOPSQUAT_SUSPECT"),
        }

        return WorkspaceAuditReport(
            workspace_root=str(self.root_resolved),
            files_scanned=self._files_scanned,
            files_skipped=self._files_skipped,
            symbols_indexed=total_symbols,
            language_counts=dict(self._language_counts),
            citation_findings=citation_findings,
            dependency_findings=dep_findings,
            security_warnings=list(self._security_warnings),
            summary=summary,
        )
