"""Best-effort evaluation of the C++ found in FPP phase code and topology .cpp files.

Sizes are often written as ``ComCcsdsConfig::BuffMgr::commsBuffSize`` or
``Ports_ComPacketQueue::NUM_CONSTANTS + Ports_ComBufferQueue::FILE``. We map
``::`` to ``.``, resolve identifiers through a caller-supplied resolver (FPP
constants, enum constants, config header values) and evaluate the remaining
integer arithmetic safely.
"""

from __future__ import annotations

import ast
import operator
import re
from typing import Callable, Optional

Resolver = Callable[[str], Optional[int]]

_IDENT = re.compile(r"(?<![\w.])((?:::)?[A-Za-z_]\w*(?:\s*(?:::|\.)\s*[A-Za-z_]\w*)*)")
_INT = re.compile(r"\b(0[xX][0-9a-fA-F]+|\d+)([uUlL]*)\b")
_CAST = re.compile(r"static_cast\s*<[^>]*>")
_DP_PACKET_SIZE = re.compile(r"(?:\bFw\s*::\s*)?\bDpContainer\s*::\s*getPacketSizeForDataSize\s*\(")
_CSTYLE_CAST = re.compile(r"\(\s*(?:const\s+)?(?:U8|U16|U32|U64|I8|I16|I32|I64|FwSizeType|FwIndexType|size_t|unsigned|int|NATIVE_UINT_TYPE|NATIVE_INT_TYPE)\s*\)")

_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Div: operator.floordiv,
    ast.Mod: operator.mod,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
    ast.BitOr: operator.or_,
    ast.BitAnd: operator.and_,
}


def _safe_eval(node: ast.AST) -> int:
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        return _BINOPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _safe_eval(node.operand)
        return -v if isinstance(node.op, ast.USub) else v
    raise ValueError("unsupported expression")


def _int_literal(text: str) -> int:
    """C++ integer literal: a leading 0 (without x/b) means octal, which Python's int(x, 0) rejects."""
    if len(text) > 1 and text[0] == "0" and text[1] not in "xXbB":
        return int(text, 8)
    return int(text, 0)


def evaluate(expr: str, resolve: Resolver) -> Optional[int]:
    """Evaluate a C++ integer expression; return None if anything is unresolved."""
    if expr is None:
        return None
    text = expr.strip().rstrip(";")
    if not text:
        return None
    text = _CAST.sub("", text)
    text = _CSTYLE_CAST.sub("", text)
    # Fw::DpContainer::getPacketSizeForDataSize(n) == MIN_PACKET_SIZE + n
    text = _DP_PACKET_SIZE.sub("(Fw::DpContainer::MIN_PACKET_SIZE + ", text)
    # Integer literals: strip suffixes, normalise hex
    text = _INT.sub(lambda m: str(_int_literal(m.group(1))), text)

    unresolved: list[str] = []

    def sub_ident(m: re.Match) -> str:
        name = re.sub(r"\s+", "", m.group(1)).replace("::", ".").lstrip(".")
        if name in ("true", "false"):
            return "1" if name == "true" else "0"
        v = resolve(name)
        if v is None:
            unresolved.append(name)
            return "0"
        return f"({int(v)})"

    text = _IDENT.sub(sub_ident, text)
    if unresolved:
        return None
    text = text.replace("/", "//").replace("////", "//").strip()
    try:
        return int(_safe_eval(ast.parse(text, mode="eval")))
    except Exception:
        return None


def split_args(arg_text: str) -> list[str]:
    """Split a C++ argument list on top-level commas."""
    args, depth, cur = [], 0, []
    for ch in arg_text:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        args.append("".join(cur).strip())
    return args


def find_calls(code: str, receiver: str, method: str) -> list[list[str]]:
    """Find ``receiver.method(args)`` (or ``receiver->method``) calls; return arg lists.

    ``receiver`` may be qualified (``ComCcsds::frameAccumulator``); the
    unqualified form also matches.
    """
    code = strip_comments(code)
    names = {receiver, receiver.split("::")[-1], receiver.split(".")[-1]}
    out = []
    for name in names:
        pat = re.compile(r"(?<![\w:.])(?:\w+::)*" + re.escape(name) + r"\s*(?:\.|->)\s*" + re.escape(method) + r"\s*\(")
        for m in pat.finditer(code):
            depth, i = 1, m.end()
            while i < len(code) and depth:
                if code[i] == "(":
                    depth += 1
                elif code[i] == ")":
                    depth -= 1
                i += 1
            args = split_args(code[m.end() : i - 1])
            if args not in out:
                out.append(args)
    return out


def _block_at(code: str, i: int) -> Optional[str]:
    """Body of the ``{...}`` block whose opening brace is at ``code[i]``."""
    depth, j = 1, i + 1
    while j < len(code) and depth:
        depth += {"{": 1, "}": -1}.get(code[j], 0)
        j += 1
    return code[i + 1 : j - 1] if depth == 0 else None


def buffer_forwards(code: str, component: str, port: str) -> Optional[list[str]]:
    """Output ports the ``Fw::Buffer`` received by ``<component>::<port>_handler`` is passed to; None if not determinable.

    Known only when the handler uses the buffer just through its own methods (``buf.getSize()``) and as the
    second argument of ``*_out(...)`` calls. Storing it or handing it to any other function makes it unknown.
    """
    code = strip_comments(code)
    m = re.search(r"\b" + re.escape(component) + r"\w*\s*::\s*" + re.escape(port) + r"_handler\s*\(([^)]*)\)\s*(?:const\s*)?\{", code)
    if not m:
        return None
    pm = re.search(r"Fw::Buffer\s*&?\s*(\w+)", m.group(1))
    body = _block_at(code, m.end() - 1)
    if not pm or body is None:
        return None
    name = re.escape(pm.group(1))
    out_call = re.compile(r"(\w+)_out\s*\(\s*[^,()]+(?:\([^()]*\))?\s*,\s*" + name + r"\s*[,)]")
    forwards = sorted(set(out_call.findall(body)))
    rest = re.sub(r"\b" + name + r"\s*\.\s*\w+\s*\(", "", out_call.sub("", body))
    return None if re.search(r"\b" + name + r"\b", rest) else forwards


def strip_comments(code: str) -> str:
    code = re.sub(r"/\*.*?\*/", " ", code, flags=re.S)
    return re.sub(r"//[^\n]*", "", code)


_BIN_ASSIGN = re.compile(r"bins\s*\[\s*([^\]]+?)\s*\]\s*\.\s*(bufferSize|numBuffers)\s*=\s*([^;]+);")
_ENTRY_ASSIGN = re.compile(r"entries\s*\[\s*([^\]]+?)\s*\]\s*\.\s*(depth|priority)\s*=\s*([^;]+);")
_USING_NS = re.compile(r"using\s+namespace\s+([\w:]+)\s*;")
_DIVIDER_SET = re.compile(r"DividerSet\s+(\w+)\s*(?:=\s*)?\{\s*\{(.*?)\}\s*\}\s*;", re.S)


def using_namespaces(code: str) -> list[str]:
    return [ns.replace("::", ".") for ns in _USING_NS.findall(code)]


def extract_bins(code: str) -> dict[str, dict[str, str]]:
    """Return {index_expr: {"bufferSize": expr, "numBuffers": expr}} from BufferBins assignments."""
    out: dict[str, dict[str, str]] = {}
    for idx, field_, expr in _BIN_ASSIGN.findall(strip_comments(code)):
        out.setdefault(idx.strip(), {})[field_] = expr.strip()
    return out


def extract_entries(code: str) -> dict[str, dict[str, str]]:
    """Return {index_expr: {"depth": expr, "priority": expr}} from ComQueue table assignments."""
    out: dict[str, dict[str, str]] = {}
    for idx, field_, expr in _ENTRY_ASSIGN.findall(strip_comments(code)):
        out.setdefault(idx.strip(), {})[field_] = expr.strip()
    return out


def extract_divider_sets(code: str) -> dict[str, list[tuple[str, str]]]:
    """Parse ``Svc::RateGroupDriver::DividerSet name{{{1, 0}, {2, 0}}};``."""
    out = {}
    for name, body in _DIVIDER_SET.findall(strip_comments(code)):
        pairs = re.findall(r"\{\s*([^,{}]+?)\s*,\s*([^,{}]+?)\s*\}", body)
        if not pairs:  # {1, 2, 4} style (older API: divisors only)
            pairs = [(v.strip(), "0") for v in body.strip("{} ").split(",") if v.strip()]
        out[name] = pairs
    return out


_BIN_INIT = re.compile(r"BufferBins\s+(\w+)\s*=\s*(\{.*?\})\s*;", re.S)
_CPP_CONST = re.compile(r"(?:static\s+)?(?:constexpr|const)\s+(?:static\s+)?[\w:]+\s+(\w+)\s*=\s*([^;{}]+);")
_ENTRY_ALIAS = re.compile(r"[\w:]+\s*&\s*(\w+)\s*=\s*\w+(?:\.|->)entries\s*\[\s*([^\]]+?)\s*\]\s*;")
_FOR_LOOP = re.compile(
    r"for\s*\(\s*(?:[\w:]+\s+)?(\w+)\s*=\s*([^;]+?)\s*;\s*\1\s*<\s*([^;]+?)\s*;[^)]*\)\s*\{([^{}]*)\}", re.S)


_BIN_PAIR = re.compile(r"\{\s*((?:[^,{}()]|\([^()]*(?:\([^()]*\)[^()]*)*\))+?)\s*,\s*((?:[^,{}()]|\([^()]*\))+?)\s*\}")
_STRUCT_INIT = re.compile(r"\b(\w+)\s*=\s*\{")


def _bin_pairs(body: str) -> dict[str, dict[str, str]]:
    return {str(i): {"bufferSize": s.strip(), "numBuffers": c.strip()} for i, (s, c) in enumerate(_BIN_PAIR.findall(body))}


def extract_bin_initializers(code: str) -> dict[str, dict[str, dict[str, str]]]:
    """Bin tables keyed by variable name.

    ``BufferBins NAME = {{size, count}, ...};`` gives NAME; a struct initializer with a ``.bins`` member,
    ``Config NAME = { .bins = {{size, count}}, ... };``, gives ``NAME.bins``.
    """
    code = strip_comments(code)
    out: dict[str, dict[str, dict[str, str]]] = {}
    for name, body in _BIN_INIT.findall(code):
        pairs = _bin_pairs(body)
        if pairs:
            out[name] = pairs
    for m in _STRUCT_INIT.finditer(code):
        body = _block_at(code, m.end() - 1)
        b = re.search(r"\.\s*bins\s*=\s*\{", body or "")
        if b:
            pairs = _bin_pairs(_block_at(body, b.end() - 1) or "")
            if pairs:
                out[m.group(1) + ".bins"] = pairs
    return out


_ENUM_BODY = re.compile(r"\benum\s+(?:class\s+|struct\s+)?(?:\w+\s*)?(?::\s*[\w:\s]+?)?\{([^{}]*)\}")


def extract_cpp_consts(code: str) -> dict[str, str]:
    """``static const U32 NAME = expr;`` and enumerators of ``enum { NAME = expr, ... };`` -> {NAME: expr}."""
    code = strip_comments(code)
    out = {n: e.strip() for n, e in _CPP_CONST.findall(code)}
    for body in _ENUM_BODY.findall(code):
        nxt = 0
        for item in split_args(body):
            name, _, expr = item.partition("=")
            name, expr = name.strip(), expr.strip()
            if not re.fullmatch(r"[A-Za-z_]\w*", name):
                continue
            if not expr:
                expr = str(nxt)
            out[name] = expr
            v = evaluate(expr, lambda n: None)
            nxt = v + 1 if v is not None else nxt + 1
    return out


def expand_entry_code(code: str, resolve: Resolver) -> str:
    """Rewrite ``Type& e = t.entries[N]; e.depth = ..`` and ``for (i..) t.entries[i].depth = ..`` into plain
    ``entries[N].depth = ..`` assignments so :func:`extract_entries` sees them."""
    code = strip_comments(code)
    for alias, idx in _ENTRY_ALIAS.findall(code):
        code = re.sub(r"\b" + re.escape(alias) + r"\s*\.\s*(depth|priority)\b", lambda m: f"entries[{idx}].{m.group(1)}", code)

    def unroll(m: re.Match) -> str:
        var, start, end, body = m.groups()
        lo, hi = evaluate(start, resolve), evaluate(end, resolve)
        if lo is None or hi is None or hi - lo > 4096:
            return m.group(0)
        pat = re.compile(r"entries\s*\[\s*" + re.escape(var) + r"\s*\]")
        return "\n".join(pat.sub(f"entries[{k}]", body) for k in range(lo, hi))

    return _FOR_LOOP.sub(unroll, code)
