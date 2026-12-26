"""tree-sitter AST chunker extracting symbols, imports, call sites, and oversized-function splits."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from tree_sitter import Language, Node, Parser
import tree_sitter_javascript as tsjs
import tree_sitter_python as tspython
import tree_sitter_typescript as tsts

PY_LANGUAGE = Language(tspython.language())
JS_LANGUAGE = Language(tsjs.language())
TS_LANGUAGE = Language(tsts.language_typescript())
TSX_LANGUAGE = Language(tsts.language_tsx())

_LANGUAGE_MAP = {
    "python": PY_LANGUAGE,
    "javascript": JS_LANGUAGE,
    "typescript": TS_LANGUAGE,
    "tsx": TSX_LANGUAGE,
}

MAX_SYMBOL_LINES = 120
WINDOW_OVERLAP_LINES = 15

PYTHON_BUILTINS_NOISE = {
    "print", "len", "str", "int", "float", "bool", "dict", "list", "set", "tuple",
    "range", "enumerate", "zip", "sum", "min", "max", "round", "sorted", "abs",
    "isinstance", "issubclass", "hasattr", "getattr", "setattr", "super", "type",
    "any", "all", "map", "filter", "open", "repr", "id", "next", "iter", "format",
    "append", "extend", "get", "items", "keys", "values", "pop", "strip", "lower",
    "upper", "split", "join", "replace", "startswith", "endswith", "encode", "decode",
    "isoformat", "fromisoformat", "utcnow", "now", "dumps", "loads", "urlsafe_b64encode",
    "urlsafe_b64decode", "b64encode", "b64decode", "hexdigest", "compare_digest",
    "ValueError", "TypeError", "KeyError", "RuntimeError", "PermissionError",
    "TimeoutError", "Exception", "OSError", "json", "fetch", "JSON", "Error",
    "console", "log", "stringify", "parse", "NumberFormat", "push", "slice",
}


def split_identifier_tokens(text: str) -> str:
    """Split camelCase and snake_case identifiers into searchable tokens."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    s = re.sub(r"[_./:\\-]+", " ", s)
    return " ".join(tok.lower() for tok in re.findall(r"[A-Za-z0-9]+", s))


@dataclass
class ParsedImport:
    source_file: str
    raw_import: str
    imported_module: str
    imported_name: str | None
    alias: str | None
    line_number: int


@dataclass
class ParsedCall:
    caller_qualified_name: str
    callee_expr: str
    callee_name: str
    line_number: int


@dataclass
class ParsedSymbol:
    file_path: str
    name: str
    qualified_name: str
    symbol_type: str  # function | method | class | interface | module
    parent_class: str | None
    signature: str
    docstring: str
    start_line: int
    end_line: int
    code: str
    enriched_text: str
    language: str
    chunk_part: int = 0
    total_parts: int = 1
    calls: list[ParsedCall] = field(default_factory=list)


@dataclass
class ParsedFile:
    file_path: str
    language: str
    symbols: list[ParsedSymbol]
    imports: list[ParsedImport]
    module_summary: str


def _node_text(node: Node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _get_parser(language: str) -> Parser:
    lang_obj = _LANGUAGE_MAP.get(language, PY_LANGUAGE)
    return Parser(lang_obj)


def _extract_python_docstring(body_node: Node | None, src: bytes) -> str:
    if not body_node or not body_node.children:
        return ""
    first = body_node.children[0]
    if first.type == "expression_statement" and first.children:
        expr = first.children[0]
        if expr.type == "string":
            raw = _node_text(expr, src).strip()
            for q in ('"""', "'''", '"', "'"):
                if raw.startswith(q) and raw.endswith(q) and len(raw) >= 2 * len(q):
                    return raw[len(q):-len(q)].strip()
            return raw
    return ""


def _extract_leading_comment(node: Node, lines: list[str]) -> str:
    """Grab JSDoc/leading comment lines directly above a JS/TS declaration."""
    start_idx = node.start_point[0] - 1
    collected: list[str] = []
    while start_idx >= 0:
        line = lines[start_idx].strip()
        if line.startswith(("//", "*", "/*", "/**")) or line.endswith("*/"):
            cleaned = re.sub(r"^(/\*+|\*+/|\*|//)\s?", "", line).replace("*/", "").strip()
            if cleaned:
                collected.append(cleaned)
            start_idx -= 1
            if line.startswith("/*"):
                break
        elif not line and collected:
            break
        else:
            break
    return " ".join(reversed(collected))


def _signature_from_node(node: Node, src: bytes, language: str) -> str:
    text = _node_text(node, src)
    first_lines = text.splitlines()
    if language == "python":
        sig_parts = []
        for ln in first_lines[:8]:
            sig_parts.append(ln.strip())
            if ln.rstrip().endswith(":"):
                break
        return " ".join(sig_parts)
    # JS/TS
    sig_parts = []
    for ln in first_lines[:6]:
        sig_parts.append(ln.strip())
        if "{" in ln or ";" in ln:
            break
    return " ".join(sig_parts).split("{")[0].strip()


def _collect_calls_in_node(
    node: Node,
    src: bytes,
    language: str,
    caller_qname: str,
    skip_nested_defs: bool = True,
) -> list[ParsedCall]:
    calls: list[ParsedCall] = []

    def walk(cur: Node) -> None:
        if skip_nested_defs and cur is not node and cur.type in (
            "function_definition",
            "class_definition",
            "function_declaration",
            "method_definition",
            "class_declaration",
        ):
            return
        if language == "python" and cur.type == "call":
            func = cur.child_by_field_name("function")
            if func is not None:
                expr = _node_text(func, src).strip()
                callee_name = expr.split(".")[-1].strip()
                if callee_name and callee_name not in PYTHON_BUILTINS_NOISE and len(callee_name) > 1:
                    calls.append(
                        ParsedCall(
                            caller_qualified_name=caller_qname,
                            callee_expr=expr,
                            callee_name=callee_name,
                            line_number=cur.start_point[0] + 1,
                        )
                    )
        elif language != "python" and cur.type == "call_expression":
            func = cur.child_by_field_name("function")
            if func is not None:
                expr = _node_text(func, src).strip()
                callee_name = expr.split(".")[-1].strip()
                if callee_name and callee_name not in PYTHON_BUILTINS_NOISE and len(callee_name) > 1:
                    calls.append(
                        ParsedCall(
                            caller_qualified_name=caller_qname,
                            callee_expr=expr,
                            callee_name=callee_name,
                            line_number=cur.start_point[0] + 1,
                        )
                    )
        for child in cur.children:
            walk(child)

    walk(node)
    return calls


def _build_enriched_text(
    file_path: str,
    parent_class: str | None,
    symbol_type: str,
    name: str,
    signature: str,
    docstring: str,
    code: str,
) -> str:
    header_parts = [
        f"File: {file_path}",
        f"Symbol: {parent_class + '.' if parent_class else ''}{name} ({symbol_type})",
        f"Signature: {signature}",
    ]
    if docstring:
        header_parts.append(f"Docstring: {docstring}")
    header_parts.append(f"Tokens: {split_identifier_tokens(file_path)} {split_identifier_tokens(name)} {split_identifier_tokens(docstring)}")
    return "\n".join(header_parts) + "\n" + code


def _split_oversized_symbol(sym: ParsedSymbol) -> list[ParsedSymbol]:
    """Split functions/classes larger than MAX_SYMBOL_LINES while preserving signature context."""
    lines = sym.code.splitlines()
    if len(lines) <= MAX_SYMBOL_LINES:
        return [sym]

    parts: list[ParsedSymbol] = []
    step = MAX_SYMBOL_LINES - WINDOW_OVERLAP_LINES
    ranges: list[tuple[int, int]] = []
    idx = 0
    while idx < len(lines):
        end = min(len(lines), idx + MAX_SYMBOL_LINES)
        ranges.append((idx, end))
        if end >= len(lines):
            break
        idx += step

    total = len(ranges)
    for part_idx, (s_off, e_off) in enumerate(ranges):
        chunk_lines = lines[s_off:e_off]
        prefix = f"# [continued from {sym.signature}]\n" if part_idx > 0 else ""
        part_code = prefix + "\n".join(chunk_lines)
        start_line = sym.start_line + s_off
        end_line = sym.start_line + e_off - 1
        part_calls = [c for c in sym.calls if start_line <= c.line_number <= end_line]
        parts.append(
            ParsedSymbol(
                file_path=sym.file_path,
                name=sym.name,
                qualified_name=sym.qualified_name,
                symbol_type=sym.symbol_type,
                parent_class=sym.parent_class,
                signature=sym.signature,
                docstring=sym.docstring,
                start_line=start_line,
                end_line=end_line,
                code=part_code,
                enriched_text=_build_enriched_text(
                    sym.file_path, sym.parent_class, sym.symbol_type, sym.name, sym.signature, sym.docstring, part_code
                ),
                language=sym.language,
                chunk_part=part_idx,
                total_parts=total,
                calls=part_calls,
            )
        )
    return parts


def _parse_python(file_path: str, content: str) -> ParsedFile:
    src = content.encode("utf-8", errors="replace")
    parser = _get_parser("python")
    tree = parser.parse(src)
    root = tree.root_node

    imports: list[ParsedImport] = []
    symbols: list[ParsedSymbol] = []
    module_doc = _extract_python_docstring(root, src)

    def handle_import(node: Node) -> None:
        raw = _node_text(node, src).strip()
        line_no = node.start_point[0] + 1
        if node.type == "import_statement":
            for child in node.children:
                if child.type == "dotted_name":
                    mod = _node_text(child, src).strip()
                    imports.append(ParsedImport(file_path, raw, mod, None, None, line_no))
                elif child.type == "aliased_import":
                    name_node = child.child_by_field_name("name")
                    alias_node = child.child_by_field_name("alias")
                    if name_node:
                        imports.append(
                            ParsedImport(
                                file_path,
                                raw,
                                _node_text(name_node, src).strip(),
                                None,
                                _node_text(alias_node, src).strip() if alias_node else None,
                                line_no,
                            )
                        )
        elif node.type == "import_from_statement":
            mod_node = node.child_by_field_name("module_name")
            mod_name = _node_text(mod_node, src).strip() if mod_node else ""
            # Handle relative imports like "from . import foo"
            if not mod_name:
                for ch in node.children:
                    if ch.type == "relative_import":
                        mod_name = _node_text(ch, src).strip()
                        break
            for child in node.named_children:
                if child == mod_node:
                    continue
                if child.type == "dotted_name":
                    imported = _node_text(child, src).strip()
                    imports.append(ParsedImport(file_path, raw, mod_name, imported, None, line_no))
                elif child.type == "aliased_import":
                    name_node = child.child_by_field_name("name")
                    alias_node = child.child_by_field_name("alias")
                    if name_node:
                        imports.append(
                            ParsedImport(
                                file_path,
                                raw,
                                mod_name,
                                _node_text(name_node, src).strip(),
                                _node_text(alias_node, src).strip() if alias_node else None,
                                line_no,
                            )
                        )

    def handle_def(node: Node, parent_class: str | None = None, decorators: list[str] | None = None) -> None:
        if node.type == "decorated_definition":
            decs = [_node_text(c, src).strip() for c in node.children if c.type == "decorator"]
            defn = node.child_by_field_name("definition")
            if defn:
                handle_def(defn, parent_class=parent_class, decorators=decs)
            return

        name_node = node.child_by_field_name("name")
        if not name_node:
            return
        name = _node_text(name_node, src).strip()
        body_node = node.child_by_field_name("body")
        docstring = _extract_python_docstring(body_node, src)
        sig = _signature_from_node(node, src, "python")
        if decorators:
            sig = " ".join(decorators) + " " + sig

        start_line = node.start_point[0] + 1
        end_line = node.end_point[0] + 1
        code = _node_text(node, src)
        if decorators:
            code = "\n".join(decorators) + "\n" + code
            start_line = max(1, start_line - len(decorators))

        if node.type == "class_definition":
            sym_type = "class"
            qname = f"{parent_class}.{name}" if parent_class else name
            calls = _collect_calls_in_node(node, src, "python", qname, skip_nested_defs=True)
            # Class header + summary chunk (keep compact if methods are extracted separately)
            sym = ParsedSymbol(
                file_path=file_path,
                name=name,
                qualified_name=qname,
                symbol_type=sym_type,
                parent_class=parent_class,
                signature=sig,
                docstring=docstring,
                start_line=start_line,
                end_line=end_line,
                code=code,
                enriched_text=_build_enriched_text(file_path, parent_class, sym_type, name, sig, docstring, code),
                language="python",
                calls=calls,
            )
            symbols.extend(_split_oversized_symbol(sym))
            if body_node:
                for child in body_node.children:
                    if child.type in ("function_definition", "class_definition", "decorated_definition"):
                        handle_def(child, parent_class=qname)
        elif node.type == "function_definition":
            sym_type = "method" if parent_class else "function"
            qname = f"{parent_class}.{name}" if parent_class else name
            calls = _collect_calls_in_node(node, src, "python", qname, skip_nested_defs=False)
            sym = ParsedSymbol(
                file_path=file_path,
                name=name,
                qualified_name=qname,
                symbol_type=sym_type,
                parent_class=parent_class,
                signature=sig,
                docstring=docstring,
                start_line=start_line,
                end_line=end_line,
                code=code,
                enriched_text=_build_enriched_text(file_path, parent_class, sym_type, name, sig, docstring, code),
                language="python",
                calls=calls,
            )
            symbols.extend(_split_oversized_symbol(sym))

    for child in root.children:
        if child.type in ("import_statement", "import_from_statement"):
            handle_import(child)
        elif child.type in ("function_definition", "class_definition", "decorated_definition"):
            handle_def(child)

    if not symbols:
        # Store module-level fallback symbol so config/script files are still searchable
        lines = content.splitlines()
        symbols.append(
            ParsedSymbol(
                file_path=file_path,
                name=file_path.split("/")[-1],
                qualified_name=file_path,
                symbol_type="module",
                parent_class=None,
                signature=f"module {file_path}",
                docstring=module_doc,
                start_line=1,
                end_line=max(1, len(lines)),
                code=content,
                enriched_text=_build_enriched_text(
                    file_path, None, "module", file_path.split("/")[-1], f"module {file_path}", module_doc, content
                ),
                language="python",
                calls=_collect_calls_in_node(root, src, "python", file_path, skip_nested_defs=False),
            )
        )

    sym_names = ", ".join(dict.fromkeys(s.qualified_name for s in symbols[:10]))
    summary = module_doc or f"Defines: {sym_names}" if sym_names else f"Python module {file_path}"
    return ParsedFile(file_path=file_path, language="python", symbols=symbols, imports=imports, module_summary=summary)


def _parse_js_ts(file_path: str, content: str, language: str) -> ParsedFile:
    src = content.encode("utf-8", errors="replace")
    lines = content.splitlines()
    parser = _get_parser(language)
    tree = parser.parse(src)
    root = tree.root_node

    imports: list[ParsedImport] = []
    symbols: list[ParsedSymbol] = []

    def extract_import(node: Node) -> None:
        raw = _node_text(node, src).strip()
        line_no = node.start_point[0] + 1
        source_node = node.child_by_field_name("source")
        mod = _node_text(source_node, src).strip().strip("'\"") if source_node else ""
        if mod:
            names = re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\b", raw.split("from")[0].replace("import", ""))
            if names:
                for nm in names[:12]:
                    imports.append(ParsedImport(file_path, raw, mod, nm, None, line_no))
            else:
                imports.append(ParsedImport(file_path, raw, mod, None, None, line_no))

    def handle_node(node: Node, parent_class: str | None = None) -> None:
        if node.type == "export_statement":
            for child in node.named_children:
                handle_node(child, parent_class=parent_class)
            return
        if node.type == "import_statement":
            extract_import(node)
            return

        if node.type in ("function_declaration", "method_definition"):
            name_node = node.child_by_field_name("name")
            if not name_node:
                return
            name = _node_text(name_node, src).strip()
            qname = f"{parent_class}.{name}" if parent_class else name
            sym_type = "method" if parent_class else "function"
            doc = _extract_leading_comment(node, lines)
            sig = _signature_from_node(node, src, language)
            code = _node_text(node, src)
            sym = ParsedSymbol(
                file_path=file_path,
                name=name,
                qualified_name=qname,
                symbol_type=sym_type,
                parent_class=parent_class,
                signature=sig,
                docstring=doc,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                code=code,
                enriched_text=_build_enriched_text(file_path, parent_class, sym_type, name, sig, doc, code),
                language=language,
                calls=_collect_calls_in_node(node, src, language, qname, skip_nested_defs=False),
            )
            symbols.extend(_split_oversized_symbol(sym))
        elif node.type in ("class_declaration", "interface_declaration", "type_alias_declaration"):
            name_node = node.child_by_field_name("name")
            if not name_node:
                return
            name = _node_text(name_node, src).strip()
            qname = f"{parent_class}.{name}" if parent_class else name
            sym_type = "interface" if "interface" in node.type else "class"
            doc = _extract_leading_comment(node, lines)
            sig = _signature_from_node(node, src, language)
            code = _node_text(node, src)
            sym = ParsedSymbol(
                file_path=file_path,
                name=name,
                qualified_name=qname,
                symbol_type=sym_type,
                parent_class=parent_class,
                signature=sig,
                docstring=doc,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                code=code,
                enriched_text=_build_enriched_text(file_path, parent_class, sym_type, name, sig, doc, code),
                language=language,
                calls=_collect_calls_in_node(node, src, language, qname, skip_nested_defs=True),
            )
            symbols.extend(_split_oversized_symbol(sym))
            body = node.child_by_field_name("body")
            if body:
                for ch in body.named_children:
                    if ch.type == "method_definition":
                        handle_node(ch, parent_class=qname)
        elif node.type == "lexical_declaration":
            # Arrow functions: export const foo = (...) => { ... }
            for dec in node.named_children:
                if dec.type == "variable_declarator":
                    name_node = dec.child_by_field_name("name")
                    val_node = dec.child_by_field_name("value")
                    if name_node and val_node and val_node.type in ("arrow_function", "function_expression"):
                        name = _node_text(name_node, src).strip()
                        doc = _extract_leading_comment(node, lines)
                        sig = _signature_from_node(node, src, language)
                        code = _node_text(node, src)
                        sym = ParsedSymbol(
                            file_path=file_path,
                            name=name,
                            qualified_name=name,
                            symbol_type="function",
                            parent_class=None,
                            signature=sig,
                            docstring=doc,
                            start_line=node.start_point[0] + 1,
                            end_line=node.end_point[0] + 1,
                            code=code,
                            enriched_text=_build_enriched_text(file_path, None, "function", name, sig, doc, code),
                            language=language,
                            calls=_collect_calls_in_node(val_node, src, language, name, skip_nested_defs=False),
                        )
                        symbols.extend(_split_oversized_symbol(sym))

    for child in root.named_children:
        handle_node(child)

    if not symbols:
        symbols.append(
            ParsedSymbol(
                file_path=file_path,
                name=file_path.split("/")[-1],
                qualified_name=file_path,
                symbol_type="module",
                parent_class=None,
                signature=f"module {file_path}",
                docstring=_extract_leading_comment(root, lines),
                start_line=1,
                end_line=max(1, len(lines)),
                code=content,
                enriched_text=_build_enriched_text(
                    file_path, None, "module", file_path.split("/")[-1], f"module {file_path}", "", content
                ),
                language=language,
                calls=_collect_calls_in_node(root, src, language, file_path, skip_nested_defs=False),
            )
        )

    sym_names = ", ".join(dict.fromkeys(s.qualified_name for s in symbols[:10]))
    summary = f"Defines: {sym_names}" if sym_names else f"{language} module {file_path}"
    return ParsedFile(file_path=file_path, language=language, symbols=symbols, imports=imports, module_summary=summary)


def parse_source_file(file_path: str, content: str, language: str) -> ParsedFile:
    """Dispatch file parsing to the appropriate tree-sitter language parser."""
    if language == "python":
        return _parse_python(file_path, content)
    return _parse_js_ts(file_path, content, language)
