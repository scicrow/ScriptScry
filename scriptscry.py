#!/usr/bin/env python3
"""ScriptScry: an interactive file map of an R or Python project, showing which files use which.

    python3 scriptscry.py <repo> [--config map.toml] [--out scriptscry.html] [--open] [--list]

R: a file uses another when it calls a function defined there. Python: when it imports from it.
The page is one self-contained HTML file; ELK (vendored in vendor/) lays out the files and
routes the links. Each file's description comes from the config if it has one, else from the
file itself (Python module docstring, the comment block at the top of the file, or for R the first
roxygen title). The optional config adds a project name, a "typical use" strip, group names, per-file labels and
descriptions, and data-flow links through output files (see map.example.toml). Standard library only
(Python 3.11+).
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import os
import re
import sys
import tomllib
import webbrowser
from collections import defaultdict
from pathlib import Path

__version__ = "0.1.0"

HERE = Path(__file__).resolve().parent
TEMPLATE_HTML = HERE / "template.html"
ELK_JS = HERE / "vendor" / "elk.bundled.js"  # ELK (elkjs 0.11.1, EPL-2.0), inlined into each page

DEFAULT_EXCLUDE = [
    ".git", ".venv", "venv", "env", "renv", "node_modules", "build", "dist", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".eggs", "site-packages",
    "tests", "test", "testthat", "docs", "man", "vignettes", "inst", "planning", "data-raw",
]
NATIVE_EXT = {".c", ".cc", ".cpp", ".h", ".hpp", ".f", ".f90"}
HUB = "widely used"
NATIVE = "native code"


# ---------------------------------------------------------------------------- discovery

def discover(root: Path, cfg: dict) -> tuple[list[Path], list[Path]]:
    """Return (mapped R/Python files, native source files), as paths relative to root."""
    langs = set(cfg.get("languages") or [])
    exclude = set(cfg.get("exclude", DEFAULT_EXCLUDE))
    include = cfg.get("include")
    is_rpkg = (root / "DESCRIPTION").exists() and (root / "R").is_dir()

    def walk(base: Path):
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in exclude and not d.startswith("."))
            for f in sorted(filenames):
                yield Path(dirpath, f).relative_to(root)

    if include:
        cands = [p for inc in include for p in walk(root / inc)]
    elif is_rpkg:
        cands = list(walk(root / "R")) + (list(walk(root / "src")) if (root / "src").is_dir() else [])
        cands += [p for p in walk(root) if p.suffix == ".py" and p.parts[0] not in ("R", "src")]
    else:
        cands = list(walk(root))

    mapped, native = [], []
    for p in dict.fromkeys(cands):
        if p.suffix in (".R", ".r") and (not langs or "r" in langs):
            mapped.append(p)
        elif p.suffix == ".py" and (not langs or "python" in langs):
            mapped.append(p)
        elif p.suffix.lower() in NATIVE_EXT and "RcppExports" not in p.name:
            native.append(p)
    return mapped, native


# ---------------------------------------------------------------------------- R parsing

R_DEF = re.compile(r"^(`[^`]+`|[A-Za-z.][A-Za-z0-9._]*)\s*(<-|=)\s*function\b")
IDENT_CALL = re.compile(r"(?<![A-Za-z0-9._$@])([A-Za-z.][A-Za-z0-9._]*)\s*\(")
R_BASE_PKGS = {"base", "stats", "utils", "methods", "graphics", "grDevices", "datasets", "parallel",
               "tools", "stats4", "grid", "splines", "compiler", "tcltk"}
R_NS = re.compile(r"(?<![A-Za-z0-9._$@])([A-Za-z][A-Za-z0-9.]*):::?[A-Za-z.`]")
R_LIB = re.compile(r"\b(?:library|require|requireNamespace|loadNamespace)\s*\(\s*[\"']?([A-Za-z][A-Za-z0-9.]*)")
R_IMPORT = re.compile(r"^\s*#'\s*@import(?:From)?\s+([A-Za-z][A-Za-z0-9.]*)", re.M)


def r_strip(src: str, keep_strings: bool = False) -> str:
    """Blank out comments (and string contents unless keep_strings=True), keeping line structure."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == "#":
            j = src.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            seg = src[i:j + 1]
            if keep_strings:
                out.append(seg)
            else:
                out.append(c + re.sub(r"[^\n]", " ", seg[1:-1]) + c if len(seg) >= 2 else seg)
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


IO_EXT_RE = re.compile(
    r"(?i)[A-Za-z0-9_.*{}$<>%-]\.(csv|tsv|txt|vcf|bed|bim|fam|gds|rds|rdata|rda|json|jsonl|xlsx|xls|"
    r"parquet|feather|npz|npy|h5|hdf5|pkl|pickle|bin|i8|pbs|sh|slurm|det|assoc|png|pdf|svg)"
    r"(\.gz|\.bz2|\.xz|\.zst)?$"
)
PATH_SEG_RE = re.compile(r"^[A-Za-z0-9_.*{}$<>%-]+$")
SCRIPT_EXT_RE = re.compile(r"(?i)^[^*?{}\s]+\.(?:R|py)$")
STR_LIT_RE = re.compile(r"""(["'])((?:\\.|(?!\1)[^\\\n])*)\1""")


def is_path_hint(s: str) -> bool:
    """True when a code string literal looks like a data/output file name or multi-segment path."""
    t = s.strip()
    if "\n" in t or len(t) < 3 or len(t) > 140 or "://" in t or t.startswith(("#!", "--")):
        return False
    if t.startswith(("text/", "application/", "image/", "multipart/")):
        return False
    if IO_EXT_RE.search(t):
        return not t.endswith((".R", ".r", ".py"))
    if "/" in t and " " not in t:
        parts = [p for p in t.strip("/").split("/") if p and p not in (".", "..")]
        if len(parts) >= 2 and all(PATH_SEG_RE.match(p) for p in parts):
            return not t.endswith((".R", ".r", ".py"))
    return False


def _call_spans(code: str, names: tuple[str, ...]) -> list[str]:
    """Extract balanced parenthesised argument spans for calls to any function in `names`."""
    pat = re.compile(r"\b(?:" + "|".join(map(re.escape, names)) + r")\s*\(")
    spans = []
    for m in pat.finditer(code):
        i, n, depth = m.end(), len(code), 1
        while i < n and depth > 0:
            c = code[i]
            if c in "\"'":
                i += 1
                while i < n and code[i] != c:
                    i += 2 if code[i] == "\\" else 1
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            i += 1
        spans.append(code[m.end(): max(m.end(), i - 1)])
    return spans


def _extract_r_script_refs(span: str) -> set[str]:
    """Pull .R/.py script paths out of an R expression (handling file.path(..., 'dir', 'f.R'))."""
    refs = set()
    for fp in _call_spans(span, ("file.path",)):
        lits = [m.group(2) for m in STR_LIT_RE.finditer(fp)]
        if lits and SCRIPT_EXT_RE.match(lits[-1]):
            tail = [lits[-1]]
            for prev in reversed(lits[:-1]):
                if prev and "/" not in prev and PATH_SEG_RE.match(prev):
                    tail.insert(0, prev)
                else:
                    break
            refs.add("/".join(tail))
    for m in STR_LIT_RE.finditer(span):
        val = m.group(2).strip()
        if SCRIPT_EXT_RE.match(val):
            refs.add(val)
        else:
            for tok in val.split():
                tok = tok.strip("\"'")
                if SCRIPT_EXT_RE.match(tok):
                    refs.add(tok)
    return refs


def first_paragraph(lines: list[str], limit: int = 600) -> str:
    """Join lines up to the first blank one; long text is cut at a sentence end."""
    out = []
    for ln in lines:
        if not ln.strip():
            if out:
                break
            continue
        out.append(ln.strip())
    s = " ".join(out)
    if len(s) > limit:
        cut = s.rfind(". ", 0, limit)
        s = s[: cut + 1] if cut > 0 else s[:limit].rstrip() + "…"
    return s


def header_comment(text: str) -> str:
    """The comment block at the top of a file (R or Python), before any code: its first paragraph.
    Roxygen lines (#') belong to the object below them and are not part of it."""
    lines = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("#!") or re.match(r"#.*-\*-.*-\*-", s):
            continue
        if s.startswith("#'") or not s.startswith("#"):
            if lines or s:
                break
            continue
        lines.append(s.lstrip("#").strip())
    return first_paragraph(lines)


R_ROXY_TITLE = re.compile(r"^#'\s*(?!@)(\S.*)$")


def r_doc(text: str) -> tuple[dict | None, list[str]]:
    """(description, exported functions) of an R file. The description is the header comment,
    else the roxygen title of the first documented object."""
    exports, block, title, title_of = [], [], None, None
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("#'"):
            block.append(s)
            continue
        if block:
            m = R_DEF.match(s)
            name = m.group(1).strip("`") if m else None
            if name and any(re.match(r"#'\s*@export\b", b) for b in block):
                exports.append(name)
            if title is None and not any(re.match(r"#'\s*@noRd\b", b) for b in block):
                t = next((R_ROXY_TITLE.match(b).group(1) for b in block if R_ROXY_TITLE.match(b)), None)
                if t:
                    title, title_of = t, name
            if s:
                block = []
    head = header_comment(text)
    if head:
        return {"text": head, "source": "header comment"}, exports
    if title:
        return {"text": title, "source": f"roxygen title of {title_of}()" if title_of else "roxygen title"}, exports
    return None, exports


def parse_r(text: str, own_pkg: str | None):
    clean = r_strip(text)
    defs = [{"name": m.group(1).strip("`"), "line": ln}
            for ln, line in enumerate(clean.split("\n"), 1) if (m := R_DEF.match(line))]
    code = r_strip(text, keep_strings=True)  # comments blanked, string literals preserved
    pkgs = set(R_NS.findall(clean)) | set(R_LIB.findall(code)) | set(R_IMPORT.findall(text))
    pkgs.discard(own_pkg or "")
    external = sorted([p, "base R" if p in R_BASE_PKGS else "package"] for p in pkgs)
    active = bool(defs) or bool(re.sub(r"\bNULL\b|\s+|;", "", clean).strip("\"'"))

    # Script links via source(...) and system()/system2(...)
    script_refs = set()
    src_spans = _call_spans(code, ("source",))
    for sp in src_spans:
        script_refs |= _extract_r_script_refs(sp)
        if m := re.match(r"^\s*([A-Za-z.][A-Za-z0-9._]*)\s*(?:,|$)", sp):
            var = m.group(1)
            for am in re.finditer(rf"(?m)^\s*{re.escape(var)}\s*(?:<-|=)\s*(.+)$", code):
                # include up to 4 continuation lines for multi-line file.path(...)
                start = am.start(1)
                chunk = "\n".join(code[start:].splitlines()[:5])
                script_refs |= _extract_r_script_refs(chunk)
    for sp in _call_spans(code, ("system", "system2")):
        script_refs |= _extract_r_script_refs(sp)

    # Code-only file/path literals for --list (comments already stripped)
    seen_io, io_hints = set(), []
    for ln, line in enumerate(code.split("\n"), 1):
        for m in STR_LIT_RE.finditer(line):
            val = m.group(2).strip()
            if val not in seen_io and is_path_hint(val):
                seen_io.add(val)
                io_hints.append((ln, val))
    return defs, set(IDENT_CALL.findall(clean)), external, active, script_refs, io_hints


# ---------------------------------------------------------------------------- Python parsing

def py_module_names(root: Path, rel: Path) -> list[str]:
    """Dotted names a module can be imported by: its package-qualified name and its path relative
    to the project root (minus a src/ or lib/ prefix, for namespace packages)."""
    names, full = [], root / rel
    parts = [] if full.name == "__init__.py" else [full.stem]
    d = full.parent
    while (d / "__init__.py").exists():
        parts.insert(0, d.name)
        if d == d.parent:
            break
        d = d.parent
    if parts:
        names.append(".".join(parts))
    rp = list(rel.with_suffix("").parts)
    if rp and rp[0] in ("src", "lib"):
        rp = rp[1:]
    if rp and rp[-1] == "__init__":
        rp = rp[:-1]
    if rp:
        names.append(".".join(rp))
    return list(dict.fromkeys(names))


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """IDs of ast.Constant nodes that sit in module/class/function docstring position."""
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                ids.add(id(first.value))
    return ids


def _fstr_text(node: ast.JoinedStr) -> str:
    parts = []
    for v in node.values:
        if isinstance(v, ast.Constant) and isinstance(v.value, str):
            parts.append(v.value)
        elif isinstance(v, ast.FormattedValue):
            if isinstance(v.value, ast.Name):
                parts.append("{" + v.value.id + "}")
            elif isinstance(v.value, ast.Attribute) and isinstance(v.value.value, ast.Name):
                parts.append(f"{{{v.value.value.id}.{v.value.attr}}}")
            else:
                parts.append("{*}")
    return "".join(parts)


def _join_tail_strings(expr: ast.AST) -> str | None:
    """Trailing joined literal path from os.path.join(..., 'r', 'x.R') or Path(...) / 'r' / 'x.R'."""
    if isinstance(expr, ast.Call):
        fn = expr.func
        is_join = (isinstance(fn, ast.Attribute) and fn.attr == "join") or (
            isinstance(fn, ast.Name) and fn.id == "join")
        if is_join and expr.args:
            tail = []
            for a in reversed(expr.args):
                if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value:
                    tail.insert(0, a.value.strip("/"))
                else:
                    break
            if tail:
                return "/".join(tail)
    elif isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
        segs = []
        cur = expr
        while isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.Div):
            if isinstance(cur.right, ast.Constant) and isinstance(cur.right.value, str):
                segs.insert(0, cur.right.value.strip("/"))
                cur = cur.left
            else:
                break
        if isinstance(cur, ast.Constant) and isinstance(cur.value, str):
            segs.insert(0, cur.value.strip("/"))
        if segs:
            return "/".join(segs)
    return None


def _py_subprocess_refs(tree: ast.Module) -> tuple[set[str], set[str]]:
    """Return (script_path_refs, dotted_module_refs) when the module spawns subprocesses."""
    uses_subproc = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name == "subprocess" for a in node.names):
            uses_subproc = True
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            uses_subproc = True
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if (isinstance(node.func.value, ast.Name) and node.func.value.id == "os"
                    and node.func.attr in ("system", "popen", "execl", "execle", "execlp", "execv", "execve", "execvp")):
                uses_subproc = True
    if not uses_subproc:
        return set(), set()

    roots = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            roots.append(node.value)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            roots.append(node.value)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id in ("subprocess", "os"):
                roots.extend(node.args)

    script_refs, mod_refs = set(), set()
    for r in roots:
        for sub in ast.walk(r):
            if joined := _join_tail_strings(sub):
                if SCRIPT_EXT_RE.match(joined):
                    script_refs.add(joined)
            if isinstance(sub, (ast.List, ast.Tuple)):
                elts = sub.elts
                for idx, e in enumerate(elts):
                    if (isinstance(e, ast.Constant) and e.value == "-m" and idx + 1 < len(elts)
                            and isinstance(elts[idx + 1], ast.Constant) and isinstance(elts[idx + 1].value, str)):
                        mod_refs.add(elts[idx + 1].value.strip())
            elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                val = sub.value.strip()
                if SCRIPT_EXT_RE.match(val):
                    script_refs.add(val)
                else:
                    for m in re.finditer(r"(?:^|\s)-m\s+([A-Za-z_][A-Za-z0-9_.]*)", val):
                        mod_refs.add(m.group(1))
                    for tok in val.split():
                        tok = tok.strip("\"'")
                        if SCRIPT_EXT_RE.match(tok):
                            script_refs.add(tok)
    return script_refs, mod_refs


def _py_is_active(tree: ast.Module, defs: list, doc_ids: set[int]) -> bool:
    if defs:
        return True
    for stmt in tree.body:
        if isinstance(stmt, (ast.Pass, ast.Import, ast.ImportFrom)):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and id(stmt.value) in doc_ids:
            continue
        if isinstance(stmt, ast.Assign) and all(
            isinstance(t, ast.Name) and t.id in ("__all__", "__version__", "__author__") for t in stmt.targets
        ):
            continue
        return True
    return False


def parse_py(text: str, modname: str, is_pkg: bool):
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        return [], set(), set(), f"Python syntax error at line {e.lineno}: {e.msg}", None, True, set(), set(), []
    defs = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs.append({"name": node.name, "line": node.lineno})
            if isinstance(node, ast.ClassDef):
                defs += [{"name": f"{node.name}.{s.name}", "line": s.lineno} for s in node.body
                         if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))]
    pkg = modname if is_pkg else modname.rpartition(".")[0]
    imports, absolute = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                imports.add(a.name)
                absolute.add(a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg.split(".") if pkg else []
                base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
                if mod:
                    absolute.add(mod)
            imports |= {f"{mod}.{a.name}" if mod else a.name for a in node.names}
            imports.add(mod)
    ds = ast.get_docstring(tree)
    head = first_paragraph(ds.splitlines()) if ds else header_comment(text)
    doc = {"text": head, "source": "module docstring" if ds else "header comment"} if head else None

    doc_ids = _docstring_nodes(tree)
    active = _py_is_active(tree, defs, doc_ids)
    script_refs, mod_refs = _py_subprocess_refs(tree)

    fstr_children = {id(c) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for c in ast.walk(n) if c is not n}
    cands = []
    for n in ast.walk(tree):
        if isinstance(n, ast.JoinedStr):
            cands.append((getattr(n, "lineno", 0), _fstr_text(n)))
        elif (isinstance(n, ast.Constant) and isinstance(n.value, str)
              and id(n) not in doc_ids and id(n) not in fstr_children):
            cands.append((getattr(n, "lineno", 0), n.value.strip()))
    cands.sort(key=lambda x: x[0])
    seen_io, io_hints = set(), []
    for ln, val in cands:
        if val not in seen_io and is_path_hint(val):
            seen_io.add(val)
            io_hints.append((ln, val))
    return defs, imports, absolute, None, doc, active, script_refs, mod_refs, io_hints


# ---------------------------------------------------------------------------- graph

def count_lines(text: str) -> int:
    return text.count("\n") + (0 if text.endswith("\n") or not text else 1)


def resolve_script_ref(ref: str, caller: str, known: set[str]) -> str | None:
    """Resolve a relative or suffix script path referenced via source() or subprocess to a repo file."""
    s = ref.strip().strip("\"'")
    if not s or any(ch in s for ch in ("*", "?", "{", "}", "%")):
        return None
    norm = Path(s).as_posix().lstrip("./")
    if norm in known:
        return norm
    rel = Path(os.path.normpath((Path(caller).parent / norm).as_posix())).as_posix()
    if rel in known:
        return rel
    matches = [k for k in known if k.endswith("/" + norm)]
    return matches[0] if len(matches) == 1 else None


def build_graph(root: Path, files: list[Path]):
    nodes, warnings, py_mods = {}, [], {}
    desc = root / "DESCRIPTION"
    m = desc.exists() and re.search(r"(?m)^Package:\s*(\S+)", desc.read_text(encoding="utf-8", errors="replace"))
    own_pkg = m.group(1) if m else None
    for p in files:
        text = (root / p).read_text(encoding="utf-8", errors="replace")
        key = p.as_posix()
        node = {"id": key, "lang": "python" if p.suffix == ".py" else "r", "lines": count_lines(text)}
        if node["lang"] == "r":
            (node["defs"], node["_calls"], node["external"],
             node["active"], node["_script_refs"], node["io_hints"]) = parse_r(text, own_pkg)
            node["doc"], node["exports"] = r_doc(text)
            node["_mod_refs"] = set()
        else:
            mods = py_module_names(root, p)
            (node["defs"], node["_imports"], node["_absolute"], err, node["doc"],
             node["active"], node["_script_refs"], node["_mod_refs"], node["io_hints"]) = parse_py(
                text, mods[0] if mods else p.stem, p.name == "__init__.py")
            node["exports"] = []
            if err:
                warnings.append(f"{key}: {err}")
            for name in mods:
                py_mods.setdefault(name, key)
        nodes[key] = node

    # R: a file uses another when it calls a function defined there (names defined once only)
    owner, dup = {}, set()
    for k, n in nodes.items():
        for d in n["defs"] if n["lang"] == "r" else []:
            if owner.setdefault(d["name"], k) != k:
                dup.add(d["name"])
    for name in dup:
        owner.pop(name, None)
    local_top = {name.split(".")[0] for name in py_mods} | {root.name}
    known_keys = set(nodes)
    edges = set()
    for k, n in nodes.items():
        for ref in n.pop("_script_refs", ()):
            if (target := resolve_script_ref(ref, k, known_keys)) and target != k:
                edges.add((target, k))
        for mod in n.pop("_mod_refs", ()):
            target = py_mods.get(f"{mod}.__main__") or py_mods.get(mod)
            if target and target != k:
                edges.add((target, k))
        if n["lang"] == "r":
            edges |= {(o, k) for c in n.pop("_calls") if (o := owner.get(c)) and o != k}
            continue
        ext = {}
        for name in n.pop("_absolute"):
            top = name.split(".")[0]
            if top and top not in local_top and top != "__future__":
                ext[top] = "standard library" if top in sys.stdlib_module_names else "package"
        n["external"] = sorted([e, v] for e, v in ext.items())
        for imp in n.pop("_imports"):
            parts = imp.split(".")
            while parts:
                target = py_mods.get(".".join(parts))
                if target:
                    if target != k:
                        edges.add((target, k))
                    break
                parts.pop()
    return nodes, sorted(edges), warnings


def tarjan(ids, adj):
    """Strongly connected components (iterative), to find files that use each other."""
    index, low, onst, st, out, cnt = {}, {}, set(), [], [], [0]
    for v in ids:
        if v in index:
            continue
        index[v] = low[v] = cnt[0]; cnt[0] += 1; st.append(v); onst.add(v)
        stack = [(v, iter(adj[v]))]
        while stack:
            u, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                stack.pop()
                if stack:
                    low[stack[-1][0]] = min(low[stack[-1][0]], low[u])
                if low[u] == index[u]:
                    comp = []
                    while True:
                        w = st.pop(); onst.discard(w); comp.append(w)
                        if w == u:
                            break
                    out.append(comp)
            elif nxt not in index:
                index[nxt] = low[nxt] = cnt[0]; cnt[0] += 1; st.append(nxt); onst.add(nxt)
                stack.append((nxt, iter(adj[nxt])))
            elif nxt in onst:
                low[u] = min(low[u], index[nxt])
    return out


def parse_data_cfg(data_cfg: dict, known: set[str]):
    """Parse [data."<artifact>"] entries into per-file reads/writes, (producer, consumer) data edges,
    the set of scripts participating in data I/O, and config validation warnings."""
    reads, writes, data_edges = defaultdict(list), defaultdict(list), defaultdict(list)
    data_files, warnings = set(), []

    def as_paths(val, field: str, art: str) -> list[str]:
        if val is None or val == "":
            return []
        if isinstance(val, str):
            items = [val]
        elif isinstance(val, list) and all(isinstance(x, str) for x in val):
            items = val
        else:
            warnings.append(f'data."{art}".{field} should be a file path or list of paths')
            return []
        out = []
        for raw in items:
            s = raw.strip()
            if not s:
                continue
            norm = Path(s).as_posix()
            if norm not in known:
                warnings.append(f'data."{art}" ({field}) references "{norm}", which is not in the source tree')
            else:
                out.append(norm)
        return list(dict.fromkeys(out))

    for art, entry in (data_cfg or {}).items():
        if not isinstance(entry, dict):
            warnings.append(f'data."{art}" must be a table (did you forget quotes around the artifact path?)')
            continue
        if entry.get("from") in (None, "", []) and entry.get("to") in (None, "", []):
            warnings.append(f'data."{art}" has neither "from" nor "to"')
            continue
        prods = as_paths(entry.get("from"), "from", art)
        cons = as_paths(entry.get("to"), "to", art)
        detail = str(entry.get("detail") or "").strip()
        for p in prods:
            writes[p].append({"artifact": art, "detail": detail, "to": cons})
            data_files.add(p)
        for c in cons:
            reads[c].append({"artifact": art, "detail": detail, "from": prods})
            data_files.add(c)
        for p in prods:
            for c in cons:
                if p != c:
                    data_edges[(p, c)].append({"artifact": art, "detail": detail})
    return reads, writes, data_edges, data_files, warnings


DOC_META_RE = re.compile(
    r"(?i)^(usage\b|author\b|created\b|modified\b|date\b|copyright\b|licen[cs]e\b|script\s*:|file\s*:|todo\b|fixme\b)"
)


def doc_review_hints(node: dict) -> list[str]:
    """Heuristic flags for --list when an extracted code description looks partial or thin."""
    doc = node.get("doc")
    if not doc:
        return []
    text, src = doc["text"].strip(), doc["source"]
    hints = []
    if src.startswith("roxygen title") and len(node.get("defs") or []) > 1:
        hints.append(f"roxygen title of 1 of {len(node['defs'])} functions")
    if DOC_META_RE.match(text):
        hints.append("looks like header metadata or CLI usage")
    if len(text.split()) < 6 or len(text) < 35:
        hints.append("very brief")
    return hints


def classify(nodes: dict, code_edges: list, data_edges: dict, data_files: set,
             file_cfg: dict, has_native: bool):
    """Column (dependency depth), group, hub and mutual flags for every file."""
    ids = sorted(nodes)
    n_other = max(len(ids) - 1, 1)
    all_edges = sorted(set(code_edges) | set(data_edges))
    code_users, adj = defaultdict(set), defaultdict(list)
    for a, b in code_edges:
        code_users[a].add(b)
    for a, b in all_edges:
        adj[a].append(b)
    # Only pure code-utility files collapse into "widely used"; upstream data producers stay drawn.
    hubs = {k for k in ids if k not in data_files and len(code_users[k]) >= max(5, 0.6 * n_other)}
    comp_of = {v: i for i, comp in enumerate(tarjan(ids, adj)) for v in comp}
    mutual = {(a, b) for a, b in all_edges if comp_of[a] == comp_of[b]}

    preds = defaultdict(list)
    for a, b in all_edges:
        if (a, b) not in mutual and a not in hubs:
            preds[b].append(a)
    col = {}

    def depth(v):
        if v not in col:
            col[v] = 0  # guard against cycles
            col[v] = 1 + max(map(depth, preds[v])) if preds[v] else 0
        return col[v]

    for v in ids:
        depth(v)

    # groups: explicit, else Python package directory, else R filename prefix shared by >= 2 files
    def r_prefix(name):
        m = re.match(r"([A-Za-z0-9]+)[-_]", name)
        return m.group(1).lower() if m else None

    prefix_count = defaultdict(int)
    for k in ids:
        if nodes[k]["lang"] == "r" and (pf := r_prefix(Path(k).name)):
            prefix_count[pf] += 1
    group = {}
    for k in ids:
        g = (file_cfg.get(k) or {}).get("group")
        if not g:
            if k in hubs:
                g = HUB
            elif has_native and Path(k).name == "RcppExports.R":
                g = NATIVE
            elif nodes[k]["lang"] == "python":
                g = Path(k).parent.as_posix() if str(Path(k).parent) != "." else "(top level)"
            else:
                pf = r_prefix(Path(k).name)
                g = pf if pf and prefix_count[pf] >= 2 else "other"
        group[k] = g
    return col, group, mutual, hubs


# ---------------------------------------------------------------------------- build

S3_GENERICS = {"print", "format", "summary", "predict", "coef", "plot", "fitted", "residuals", "logLik",
               "as.data.frame", "as.list", "as.character", "toString", "update", "vcov", "nobs", "anova",
               "simulate", "confint", "head", "tail", "length", "names", "str", "t", "c", "merge", "subset"}


def export_label(exports: list[str]) -> str:
    """Second line of a file's box: its exported functions, S3 methods summarised by generic."""
    methods = [e for e in exports if any(e.startswith(g + ".") for g in S3_GENERICS)]
    funs = [e for e in exports if e not in methods]
    if funs:
        return ", ".join(f"{e}()" for e in funs[:2]) + (f" +{len(funs) - 2}" if len(funs) > 2 else "")
    gens = list(dict.fromkeys(next(g for g in sorted(S3_GENERICS, key=len, reverse=True) if e.startswith(g + "."))
                              for e in methods))
    return ", ".join(gens[:3]) + (" …" if len(gens) > 3 else "") + " methods"


def load_config(config: Path) -> dict:
    """Read the TOML config, exiting with a one-line message if it is missing or malformed."""
    if not config.is_file():
        sys.exit(f"config file not found: {config}")
    try:
        return tomllib.loads(config.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        sys.exit(f"{config} is not valid TOML: {e}")


def build(repo: Path, config: Path | None, out: Path | None, open_after: bool = False,
          list_only: bool = False) -> Path | None:
    cfg = load_config(config) if config else {}
    root = repo.expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"not a directory: {root}")
    if not ELK_JS.is_file():
        sys.exit(f"{ELK_JS} is missing; it is inlined into the page")
    mapped, native = discover(root, cfg)
    warnings = [] if mapped else ["No R or Python files found; check the path, include and exclude."]
    nodes, code_edges, w = build_graph(root, mapped)
    warnings += w
    file_cfg = cfg.get("files") or {}
    reads, writes, data_edges, data_files, dw = parse_data_cfg(cfg.get("data") or {}, set(nodes))
    warnings += dw
    col, group, mutual, hubs = classify(nodes, code_edges, data_edges, data_files, file_cfg, bool(native))
    native_lines = sum(count_lines((root / p).read_text(encoding="utf-8", errors="replace")) for p in native)

    files, missing, sources, doc_hints = {}, [], defaultdict(int), {}
    for k, n in nodes.items():
        fc = file_cfg.get(k) or {}
        label = fc.get("label", "")
        if not label and group[k] == NATIVE and native:
            label = f"→ src/ ({native_lines} lines)"
        if not label and n["exports"]:
            label = export_label(n["exports"])
        summary, source = fc.get("summary", ""), "config"
        if not summary and n.get("doc"):
            summary, source = n["doc"]["text"], n["doc"]["source"]
        if not fc.get("summary") and group[k] == NATIVE and native and (not summary or summary.startswith("Generated")):
            summary, source = "R wrappers for the compiled code in src/, generated by Rcpp.", "generated file"
        if summary:
            sources[source.split(" of ")[0]] += 1
        else:
            source = ""
            missing.append(k)
        doc_hints[k] = doc_review_hints(n) if source != "config" else []
        files[k] = {"id": k, "lang": n["lang"], "lines": n["lines"], "defs": n["defs"],
                    "active": n.get("active", True),
                    "col": col[k], "group": group[k], "hub": k in hubs, "label": label,
                    "summary": summary, "summary_source": source, "external": n.get("external", []),
                    "reads": reads.get(k, []), "writes": writes.get(k, [])}
    for k in file_cfg:
        if k not in files:
            warnings.append(f'files."{k}" in the config is not in the source tree (renamed or deleted?)')

    code_set = set(code_edges)
    all_pairs = sorted(code_set | set(data_edges))
    edge_list = [
        {
            "a": a, "b": b,
            "kind": "both" if ((a, b) in code_set and (a, b) in data_edges)
                    else ("data" if (a, b) in data_edges else "code"),
            "mutual": (a, b) in mutual,
            "artifacts": data_edges.get((a, b), []),
        }
        for a, b in all_pairs
    ]

    data = {
        "name": cfg.get("name", root.name), "root": root.name,  # folder name only: no local path in shared pages
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "flow": cfg.get("flow", []), "groups": cfg.get("groups", {}),
        "native": [p.as_posix() for p in native],
        "files": files, "edges": edge_list,
        "warnings": warnings,
    }
    n_data_edges = sum(1 for e in edge_list if e["kind"] in ("data", "both"))
    n_code_edges = sum(1 for e in edge_list if e["kind"] in ("code", "both"))
    link_summary = (f"{len(edge_list)} links ({n_code_edges} code, {n_data_edges} data)"
                    if n_data_edges else f"{len(edge_list)} links")
    if list_only:
        for k in sorted(files, key=lambda k: (files[k]["group"], files[k]["col"], k)):
            f = files[k]
            hint = f"  [review: {'; '.join(doc_hints[k])}]" if doc_hints.get(k) else ""
            print(f"{k}  [lane: {f['group']}]  [label: {f['label'] or '-'}]  "
                  f"[description from: {f['summary_source'] or 'NONE'}]{hint}\n    {f['summary'] or '(no description)'}")
            raw_doc = nodes[k].get("doc")
            if f["summary_source"] == "config" and raw_doc:
                print(f"    code ({raw_doc['source']}): {raw_doc['text']}")
            hints = nodes[k].get("io_hints") or []
            if hints:
                MAX_H = 12
                shown = ", ".join(f'L{ln} "{val}"' for ln, val in hints[:MAX_H])
                more = f" (+{len(hints) - MAX_H} more)" if len(hints) > MAX_H else ""
                print(f"    code paths: {shown}{more}")
            for r in f["reads"]:
                src = f"from {', '.join(r['from'])}" if r["from"] else "external input"
                det = f" — {r['detail']}" if r["detail"] else ""
                print(f"    reads: {r['artifact']} ({src}){det}")
            for wr in f["writes"]:
                dst = f"to {', '.join(wr['to'])}" if wr["to"] else "final output"
                det = f" — {wr['detail']}" if wr["detail"] else ""
                print(f"    writes: {wr['artifact']} ({dst}){det}")
        n_flagged = sum(1 for v in doc_hints.values() if v)
        flag_note = f" ({n_flagged} flagged for review)" if n_flagged else ""
        print(f"{len(files)} files, {link_summary}; descriptions: "
              + (", ".join(f"{v} from {k}" for k, v in sorted(sources.items())) or "none")
              + f", {len(missing)} missing{flag_note}")
        for msg in warnings:
            print("  warning:", msg)
        return None
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE_HTML.read_text(encoding="utf-8")
    html = html.replace("__TITLE__", f"{data['name']} file map")
    html = html.replace("/*__DATA__*/null", blob)
    html = html.replace("<script>/*__ELK__*/</script>",
                        "<script>" + ELK_JS.read_text(encoding="utf-8").replace("</script", "<\\/script") + "</script>", 1)
    out = out or ((config.parent if config else Path.cwd()) / "scriptscry.html")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html, encoding="utf-8")
    except OSError as e:
        sys.exit(f"could not write {out}: {e.strerror or e}")
    print(f"Wrote {out}  ({len(nodes)} files, {link_summary}, {len(warnings)} warnings)")
    print("  descriptions: " + (", ".join(f"{v} from {k}" for k, v in sorted(sources.items())) or "none")
          + f", {len(missing)} missing")
    for k in sorted(missing):
        print("  no description:", k)
    for msg in warnings:
        print("  warning:", msg)
    if open_after:
        webbrowser.open(out.resolve().as_uri())
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"ScriptScry {__version__}")
    ap.add_argument("repo", type=Path, help="the project to map")
    ap.add_argument("--config", type=Path, help="optional TOML with names, groups and descriptions")
    ap.add_argument("--out", type=Path, help="output page (default: scriptscry.html next to the config, "
                                              "else in the current directory)")
    ap.add_argument("--open", action="store_true", help="open the page in a browser")
    ap.add_argument("--list", action="store_true",
                    help="print every file with its lane, label and description (and where it came from), "
                         "and write no page")
    args = ap.parse_args(argv)
    build(args.repo, args.config, args.out, args.open, args.list)


if __name__ == "__main__":
    main()
