"""Build a :class:`~fprime_sizer.model.Deployment` from FPP sources.

This is the only module that uses the ``fpp`` bindings (package
``fprime-fpp-python``), so changes there stay in one place.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from . import build_dir, config_registry, config_headers, cppexpr, prune
from .config_registry import display_path
from .model import AsyncPort, BufferBin, BufferPool, ComQueueConfig, ComQueueEntry, Connection, Deployment, Instance, ParamInfo, RateGroup
from .project import ProjectLayout, collect_cpp_files, collect_fpp_files

PATTERN_GRAPHS = {"Command", "CommandRegistration", "CommandResponse", "Events", "TextEvents", "Telemetry", "Parameters", "Time", "Health"}

# FPP constants surfaced in the report and used by the rules.
FPP_CONSTANTS = [
    "FW_COM_BUFFER_MAX_SIZE", "FW_CMD_ARG_BUFFER_MAX_SIZE", "FW_LOG_BUFFER_MAX_SIZE", "FW_TLM_BUFFER_MAX_SIZE",
    "FW_PARAM_BUFFER_MAX_SIZE", "FW_FILE_BUFFER_MAX_SIZE", "FW_SM_SIGNAL_BUFFER_MAX_SIZE", "FW_LOG_STRING_MAX_SIZE",
    "FW_CMD_STRING_MAX_SIZE", "FW_TLM_STRING_MAX_SIZE", "FW_PARAM_STRING_MAX_SIZE", "FW_FIXED_LENGTH_STRING_SIZE",
    "FW_INTERNAL_INTERFACE_STRING_MAX_SIZE", "FW_QUEUE_SIMPLE_QUEUE_ENTRIES", "ComQueueComPorts", "ComQueueBufferPorts",
    "CmdDispatcherSequencePorts", "CmdDispatcherComponentCommandPorts", "HealthPingPorts", "Svc.Ccsds.TmDataFieldSize",
    "ComCfg.AosMaxFrameFixedSize", "ComCfg.TmFrameFixedSize", "ComCfg.TcMaxFrameFixedSize",
    "StaticMemoryAllocations", "Samd21.StaticPrmDbConfig.RECORD_VALUE_SIZE", "Svc.MAX_PACKETIZER_PACKETS",
]

# Telemetry channels a component only writes when a C++ config flag is true: (component, channel) -> flag.
CONFIG_GATED_CHANNELS = {
    ("Svc.PassiveRateGroup", "PortCycleTime"): "PortCycleTime",
    ("Svc.PassiveRateGroup", "PortCycleTimeHWM"): "PortCycleTime",
}

# Serialized sizes of FPP abstract types (C++ classes), as F´ serializes them.
# Values that depend on FPP constants are given as (constant, extra bytes).
ABSTRACT_SIZES: dict[str, Any] = {
    "Fw.ComBuffer": ("FW_COM_BUFFER_MAX_SIZE", 2),
    "Fw.CmdArgBuffer": ("FW_CMD_ARG_BUFFER_MAX_SIZE", 2),
    "Fw.LogBuffer": ("FW_LOG_BUFFER_MAX_SIZE", 2),
    "Fw.TlmBuffer": ("FW_TLM_BUFFER_MAX_SIZE", 2),
    "Fw.ParamBuffer": ("FW_PARAM_BUFFER_MAX_SIZE", 2),
    "Fw.SmSignalBuffer": ("FW_SM_SIGNAL_BUFFER_MAX_SIZE", 2),
    "Fw.Time": 11,  # time base (2) + context (1) + seconds (4) + microseconds (4)
    "Fw.Buffer": 24,  # approx: data pointer + size + context
    "Fw.TlmPacket": ("FW_COM_BUFFER_MAX_SIZE", 2),
}

TIME_SIZE = 11


class FppError(RuntimeError):
    pass


FPP_MIN_VERSION = (4, 0, 1)


def _release(text: str) -> tuple[int, ...]:
    """Release segment of a version (``4.1.0rc1`` -> (4, 1, 0)), padded to three numbers."""
    import re

    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", text)
    nums = [int(n) for n in m.group(1).split(".")] if m else []
    return tuple(nums + [0] * (3 - len(nums)))


def _check_fpp_version(installed: Optional[str]) -> None:
    """Older fprime-fpp-python builds expose a different AST, which breaks pruning with confusing FPP errors."""
    if installed is None:
        return
    if _release(installed) < FPP_MIN_VERSION:
        need = ".".join(map(str, FPP_MIN_VERSION))
        raise FppError(f"fprime-fpp-python {installed} is installed but fprime-sizer needs {need} or newer: "
                       f"pip install 'fprime-fpp-python>={need}'")


def _import_fpp():
    try:
        import fpp  # type: ignore
    except ImportError as e:  # pragma: no cover - import guard
        raise FppError("The 'fpp' module is missing: pip install fprime-fpp-python") from e
    from importlib import metadata

    try:
        installed = metadata.version("fprime-fpp-python")
    except metadata.PackageNotFoundError:
        installed = None
    _check_fpp_version(installed)
    return fpp


def _enum_name(v: Any) -> str:
    s = str(v)
    return s.split(".")[-1].strip("<>").lower()


class _Loader:
    def __init__(self, model: Any, layout: ProjectLayout):
        self.m = model
        self.a = model.analysis
        self.layout = layout
        self.notes: list[str] = []
        self._const_cache: dict[str, Optional[int]] = {}
        self.header_values: dict[str, int] = {}

    # ------------------------------------------------------------------ values
    def value_of_symbol(self, sym: Any) -> Optional[int]:
        if sym is None:
            return None
        cls = type(sym).__name__
        v = self.a.value_map.get(sym.node_id)
        if v is not None:
            val = getattr(v, "value", None)
            if isinstance(val, tuple):  # enum constant (name, int)
                return int(val[1])
            if isinstance(val, bool):
                return int(val)
            if isinstance(val, int):
                return val
            if isinstance(val, float):
                return int(val)
        if cls == "EnumConstant":
            try:
                return int(str(v).split(",")[1].split(")")[0])
            except Exception:
                return None
        return None

    def lookup_int(self, name: str, scopes: Iterable[str] = ()) -> Optional[int]:
        name = name.replace("::", ".").lstrip(".")
        key = name + "|" + ",".join(scopes)
        if key in self._const_cache:
            return self._const_cache[key]
        result = None
        candidates = [name] + [f"{s}.{name}" for s in scopes if s]
        for cand in candidates:
            if cand.endswith(".NUM_CONSTANTS"):
                result = self._enum_count(cand[: -len(".NUM_CONSTANTS")])
            else:
                try:
                    sym = self.m.lookup(cand)
                except Exception:
                    sym = None
                result = self.value_of_symbol(sym)
            if result is not None:
                break
        if result is None:
            short = name.split(".")[-1]
            if short in self.header_values:
                result = self.header_values[short]
        self._const_cache[key] = result
        return result

    def constant_source(self, name: str, registry: "config_registry.ConfigRegistry") -> Optional[dict[str, Any]]:
        """Where the FPP constant ``name`` is defined, and the same-named config files that definition replaced."""
        try:
            sym = self.m.lookup(name.replace("::", "."))
            loc = sym.definition.location
            file, line = str(getattr(loc, "uri", "") or ""), int(getattr(loc, "line", 0) or 0) + 1  # Loc lines are 0-based
        except Exception:
            return None
        if file.startswith("file://"):
            file = file[len("file://"):]
        if not file:
            return None
        qn = getattr(sym, "qualified_name", None) or name.replace("::", ".")
        here = self.constant_defs(Path(file)).get(qn)
        src: dict[str, Any] = {"kind": "fpp", "file": file, "line": here[1] if here else line, "expr": here[0] if here else "", "overrides": [], "also": []}
        cf = registry.chain_of(Path(file))
        if cf:
            for r in reversed(cf.replaced):
                old = self.constant_defs(r.path).get(qn)
                if old:
                    src["overrides"].append({"file": str(r.path), "line": old[1], "expr": old[0],
                                             "value": cppexpr.evaluate(old[0], lambda n: self.lookup_int(n))})
        return src

    def expr_source(self, expr: Any, registry: "config_registry.ConfigRegistry") -> Optional[dict[str, Any]]:
        """Where an FPP expression's value comes from: the constant it names, or the expression itself."""
        if expr is None:
            return None
        sym = getattr(expr, "definition", None)
        if sym is not None and type(sym).__name__ == "Constant":
            key = sym.qualified_name
            src = self.constant_source(key, registry)
            if src:
                return {"key": key, **src}
        try:
            loc = expr.location
            file, line = str(loc.uri), int(loc.line) + 1
            if file.startswith("file://"):
                file = file[len("file://"):]
            text = Path(file).read_text(errors="ignore").splitlines()[line - 1]
            return {"key": None, "kind": "fpp", "file": file, "line": line, "expr": text.split("#")[0].strip(),
                    "overrides": [], "also": []}
        except Exception:
            return None

    def constant_defs(self, path: Path) -> dict[str, tuple[str, int]]:
        """{qualified name: (expression text, line)} for the constants one FPP file defines.

        Module nesting is followed; constants inside other blocks are skipped. Cached per file.
        """
        cache = self.__dict__.setdefault("_defs_cache", {})
        if path in cache:
            return cache[path]
        try:
            raw = path.read_text(errors="ignore")
        except OSError:
            cache[path] = {}
            return cache[path]
        # blank out comments and annotations, keeping offsets (and so line numbers)
        text = re.sub(r"[#@][^\n]*", lambda m: " " * len(m.group(0)), raw)
        stack: list[Optional[str]] = []
        out: dict[str, tuple[str, int]] = {}
        tok = re.compile(r"\bmodule\s+(\w+)\s*\{|\{|\}|\b(?:dictionary\s+)?constant\s+(\w+)\s*=\s*([^\n]*)")
        for m in tok.finditer(text):
            if m.group(1):
                stack.append(m.group(1))
            elif m.group(0) == "{":
                stack.append(None)
            elif m.group(0) == "}":
                if stack:
                    stack.pop()
            elif m.group(2) and all(stack):
                out[".".join([*stack, m.group(2)])] = (m.group(3).strip(), text.count("\n", 0, m.start()) + 1)
        cache[path] = out
        return out

    def config_constants(self, path: Path) -> list[str]:
        return list(self.constant_defs(path))

    def _enum_count(self, name: str) -> Optional[int]:
        try:
            sym = self.m.lookup(name)
        except Exception:
            return None
        if sym is None or type(sym).__name__ != "EnumType":
            return None
        node = getattr(sym, "definition", None) or getattr(sym, "node", None)
        consts = getattr(node, "constants", None)
        if consts is not None:
            return len(consts)
        try:
            return len([c for c in node.children if type(c).__name__ == "DefEnumConstant"])
        except Exception:
            return None

    def resolver(self, scopes: Iterable[str]):
        scopes = list(scopes)
        return lambda name: self.lookup_int(name, scopes)

    # ------------------------------------------------------------------ types
    def type_size(self, t: Any) -> Optional[int]:
        if t is None:
            return None
        try:
            return int(t.serialized_size)
        except Exception:
            pass
        sym = getattr(t, "def_symbol", None)
        qn = getattr(sym, "qualified_name", None) or str(t)
        spec = ABSTRACT_SIZES.get(qn)
        if spec is None:
            short = qn.split(".")[-1]
            spec = next((v for k, v in ABSTRACT_SIZES.items() if k.split(".")[-1] == short), None)
        if isinstance(spec, int):
            return spec
        if isinstance(spec, tuple):
            base = self.lookup_int(spec[0])
            return None if base is None else base + spec[1]
        return None

    def type_label(self, t: Any) -> str:
        """FPP spelling of a type for reports: qualified name of a defined type, else its primitive name."""
        if t is None:
            return "?"
        sym = getattr(t, "def_symbol", None)
        qn = getattr(sym, "qualified_name", None)
        if qn:
            return qn
        if type(t).__name__ == "String":
            n = getattr(t, "value", None)
            return f"string size {n}" if n else "string"
        return str(t)

    def channel_value_size(self, ct: Any) -> int:
        """Serialized size of a telemetry channel value (strings are truncated to FW_TLM_STRING_MAX_SIZE)."""
        s = self.type_size(ct) or 0
        if type(ct).__name__ == "String":
            cap = self.lookup_int("FW_TLM_STRING_MAX_SIZE") or s
            s = min(getattr(ct, "value", None) or cap, cap) + 2
        return s

    def params_size(self, params: Iterable[Any], string_cap: Optional[int] = None) -> Optional[int]:
        """Serialized size of a parameter list.

        ``string_cap``: F´ truncates string arguments of events (FW_LOG_STRING_MAX_SIZE)
        and telemetry (FW_TLM_STRING_MAX_SIZE) when it serializes them.
        """
        total = 0
        for p in params:
            tn = getattr(p, "type_name", None)
            t = getattr(tn, "resolved_type", None) if tn is not None else None
            s = self.type_size(t)
            if string_cap is not None and type(t).__name__ == "String":
                declared = getattr(t, "value", None) or self.lookup_int("FW_FIXED_LENGTH_STRING_SIZE") or string_cap
                s = min(declared, string_cap) + 2
            if s is None:
                return None
            total += s
        return total

    def alias_size(self, name: str, default: int) -> int:
        try:
            sym = self.m.lookup(name)
            t = self.a.type_map.get(sym.node_id)
            return int(t.serialized_size)
        except Exception:
            return default

    # ------------------------------------------------------------------ ports
    def port_type_name(self, pi: Any) -> str:
        t = getattr(pi, "type", None)
        d = getattr(t, "definition", None)
        if d is not None:
            sym = self.a.symbol_map.get(d.node_id)
            if sym is not None:
                return sym.qualified_name
            return d.name
        return "serial" if t is not None else "special"

    def port_carries_buffer(self, pi: Any) -> bool:
        t = getattr(pi, "type", None)
        d = getattr(t, "definition", None)
        if d is None:
            return False
        for p in d.params:
            rt = getattr(p.type_name, "resolved_type", None)
            sym = getattr(rt, "def_symbol", None)
            if sym is not None and getattr(sym, "qualified_name", "") == "Fw.Buffer":
                return True
        return False

    def port_kind(self, pi: Any) -> tuple[str, Optional[str], Optional[int]]:
        """(kind, queue_full, priority) for a port instance."""
        cls = type(pi).__name__
        if cls == "Internal":
            return "async", _enum_name(pi.queue_full), pi.priority
        if cls == "General":
            k = pi.kind
            name = _enum_name(k)
            if "async" in name:
                return "async", _enum_name(getattr(k, "queue_full", "assert")), getattr(k, "priority", None)
            if "guarded" in name:
                return "guarded", None, None
            if "sync" in name:
                return "sync", None, None
            return "output", None, None
        if cls == "Special":
            return ("async" if pi.is_async_input else "special"), (_enum_name(pi.queue_full) if pi.queue_full is not None else None), pi.priority
        return "unknown", None, None


# Framework namespaces: naming one of them says nothing about which configuration a deployment uses.
_NAMESPACES = {"Fw", "Svc", "Os", "Drv", "Utils", "CFDP", "Ccsds", "Components", "Ports"}


def _owner_word(qualified: str) -> str:
    """The name that identifies a constant's configuration: ``CdhCoreConfig`` for ``CdhCoreConfig.QueueSizes.x``,
    ``AsmFramerCfg`` for ``Svc.AsmFramerCfg.MaxFrameSize``, the constant itself for a top-level one."""
    parts = qualified.split(".")
    return next((p for p in parts[:-1] if p not in _NAMESPACES), parts[-1])


def _read_fpp_code(path: Path) -> str:
    try:
        return re.sub(r"[#@][^\n]*", "", path.read_text(errors="ignore"))
    except OSError:
        return ""


def _displayed(src: dict[str, Any], layout: ProjectLayout) -> dict[str, Any]:
    """Add short ``display`` paths to a value source (idempotent)."""
    if "display" not in src:
        src["display"] = display_path(src["file"], layout)
        for o in src.get("overrides", []):
            o["display"] = display_path(o["file"], layout)
        src["also"] = [display_path(a, layout) for a in src.get("also", [])]
    return src


def load(layout: ProjectLayout, topology: Optional[str] = None, excludes: Iterable[str] = (), extra_fpp: Iterable[str] = (),
         prune_unused: bool = True) -> Deployment:
    fpp = _import_fpp()
    registry = layout.config_registry()  # reconciles with the build directory, if there is one
    build = layout.build
    from_build = bool(build is not None and build.topology_sources)
    if from_build:
        # The exact files the build analyzes the topology with; configuration copies are mapped back to the source file
        # they came from (a stale copy, matching no source, is read from the build cache).
        files = list(dict.fromkeys(build_dir.source_for(f, registry, build) for f in build.fpp_files()))
        files += [Path(e).resolve() for e in extra_fpp if Path(e).resolve() not in files]
        missing = [f for f in files if not f.is_file()]
        if missing:
            raise FppError(f"The build directory {build.path} lists {len(missing)} FPP file(s) that no longer exist "
                           f"(e.g. {missing[0]}); re-run `fprime-util generate`, or pass --no-build-dir")
    else:
        files = collect_fpp_files(layout, excludes, extra_fpp)
    if not files:
        raise FppError(f"No .fpp files found for {layout.deployment_dir}")
    n_pruned = 0
    if prune_unused and not from_build:
        cpp = "\n".join(cppexpr.strip_comments(f.read_text(errors="ignore")) for f in collect_cpp_files(layout) if f.is_file())
        res = prune.prune(files, prune.default_roots(layout, files, extra_fpp), cpp_text=cpp)
        files, n_pruned = res.kept, len(res.dropped)
    model = fpp.analyze([str(f) for f in files])
    if model.has_errors:
        diags = [str(d) for d in model.diagnostics][:12]
        raise FppError(
            f"FPP analysis of {len(files)} files reported {model.error_count} error(s). First diagnostics:\n  "
            + "\n  ".join(diags)
            + "\nUse --exclude to drop unrelated .fpp files, or --fprime-root/--config-dir to point at the right sources."
        )
    ld = _Loader(model, layout)

    # C++ config headers (their values can reference FPP constants, and vice versa for phase code)
    header_values, header_sources = config_headers.resolve(registry, lambda n: ld.lookup_int(n))
    ld.header_values = header_values

    top = _select_topology(model, layout, topology)
    dep = Deployment(
        name=top.qualified_name.split(".")[-1],
        topology=top.qualified_name,
        deployment_dir=str(layout.deployment_dir),
        fprime_root=str(layout.fprime_root) if layout.fprime_root else None,
        fpp_files=len(files),
        toolchain=layout.toolchain,
    )
    dep.notes += layout.notes
    if n_pruned:
        dep.notes.append(f"Skipped {n_pruned} .fpp files the deployment does not reference (--no-prune to keep them)")
    dep.notes += registry.notes
    if build is not None:
        dep.build_dir = str(build.path)
        dep.notes += build.notes
        dep.notes.append(f"Configuration and FPP inputs read as built in {build.path}"
                         + (f" (platform {build.platform}, toolchain {build.toolchain})" if build.platform or build.toolchain else ""))
        dep.build_checks = [{"kind": c.kind, "name": c.name, "build_copy": c.build_copy,
                             "used": c.used and display_path(c.used, layout), "predicted": c.predicted and display_path(c.predicted, layout),
                             "build_copy_display": display_path(c.build_copy, layout)} for c in layout.build_checks]
    for name in FPP_CONSTANTS:
        v = ld.lookup_int(name)
        if v is not None:
            dep.constants[name] = v
            src = ld.constant_source(name, registry)
            if src:
                dep.config_sources[name] = src
    dep.config = {k: v for k, v in header_values.items() if k in config_headers.KNOWN_KEYS or k.startswith(("CMD_", "TLMCHAN", "PRMDB", "BUFFERMGR", "FILEDOWNLINK", "TELEM_ID"))
                  or k == "POSIX_THREADS_USE_LINUX_PRIORITIES"}
    for k in dep.config:
        if k in header_sources:
            dep.config_sources[k] = header_sources[k]
    for k, src in dep.config_sources.items():
        _displayed(src, layout)
        if src["also"]:
            dep.notes.append(f"{k} is defined in more than one configuration header the build uses: {src['display']} and "
                             f"{', '.join(src['also'])}. The analysis uses {src['display']}; check which one the build includes.")
    used = set(dep.config) | set(config_headers.KNOWN_KEYS)
    for key, now, old in config_headers.dropped_keys(registry, used):
        dep.notes.append(f"{display_path(now, layout)} replaces {display_path(old, layout)} as a whole but does not define {key}: "
                         "the F´ build does not merge the default's value in.")
    for f in registry.unregistered:
        keys = sorted(set(config_headers.parse_file(f)) & used)
        if keys:
            dep.notes.append(f"{display_path(f, layout)} defines {', '.join(keys)} but no register_fprime_config call lists it, "
                             "so the F´ build does not use it (nor does this analysis).")
    headers = registry.winning_files(config_registry.HEADER_SUFFIXES)
    dep.inputs = sorted({str(Path(f).resolve()) for f in [*files, *collect_cpp_files(layout), *headers,
                                                         *([layout.settings_file] if layout.settings_file else [])]})

    cpp_text = ""
    for f in collect_cpp_files(layout):
        try:
            cpp_text += "\n" + cppexpr.strip_comments(f.read_text(errors="ignore"))
        except OSError:
            pass

    enum_size = ld.alias_size("FwEnumStoreType", 4)
    index_size = ld.alias_size("FwIndexType", 2)
    chan_id_size = ld.alias_size("FwChanIdType", 4)
    opcode_size = ld.alias_size("FwOpcodeType", 4)

    # ---------------------------------------------------------------- instances
    forwards_cache: dict[str, dict[str, list[str]]] = {}
    inst_files: set[Path] = set()
    for ci in top.component_instance_map:
        comp = ci.component
        kind = _enum_name(comp.node.kind) if comp is not None else "passive"
        kind = "active" if "active" in kind else "queued" if "queued" in kind else "passive"
        qn = ci.qualified_name
        inst = Instance(
            name=qn,
            component=comp.symbol.qualified_name if comp is not None else "?",
            kind=kind,
            group=qn.rsplit(".", 1)[0] if "." in qn else dep.name,
            queue_size=ci.queue_size,
            stack_size=ci.stack_size,
            priority=ci.priority,
            cpu=ci.cpu if (ci.cpu is not None and ci.cpu >= 0) else None,
            base_id=getattr(ci, "base_id", None),
        )
        try:
            inst.location = ci.node.location.display
        except Exception:
            pass
        for node in (ci.node, getattr(getattr(comp, "symbol", None), "definition", None) if comp is not None else None):
            try:
                inst_files.add(Path(str(node.location.uri).replace("file://", "")).resolve())
            except Exception:
                pass
        for attr in ("queue_size", "stack_size", "priority", "cpu", "base_id"):
            src = ld.expr_source(getattr(ci.node, attr, None), registry)
            if src:
                inst.size_sources[attr] = src
        for spec in ci.node.init_specs:
            v = spec.phase.resolved_value
            phase = str(getattr(v, "value", ("phase",))[0]) if v is not None else "phase"
            inst.phase_code[phase] = (inst.phase_code.get(phase, "") + "\n" + spec.code).strip()
        if comp is not None:
            _fill_component(ld, inst, comp, enum_size, index_size, chan_id_size, opcode_size)
            inst.settings["buffer_forwards"] = _buffer_forwards(ld, comp, forwards_cache)
        dep.instances[qn] = inst
        for src in inst.size_sources.values():
            _displayed(src, layout)
            key = src.get("key")
            if key and key not in dep.config_sources:
                v = ld.lookup_int(key)
                if v is not None:
                    dep.constants[key] = v
                    dep.config_sources[key] = {k: v2 for k, v2 in src.items() if k != "key"}

    # Every integer constant of the configuration .fpp files the deployment is built with: framework, library,
    # subtopology (e.g. CdhCoreConfig.QueueSizes.*) and project configuration, after overrides.
    cfg_files = [f for f in files if f.suffix == ".fpp" and registry.chain_of(f) is not None]
    if not from_build:
        # The source tree also holds config for what the deployment does not use (other subtopologies, unused
        # framework features). Keep a file that defines a constant already sizing something, or whose top-level
        # module (or constant) the files defining the deployment's instances, or its own files, name.
        dep_dir = layout.deployment_dir.resolve()
        relevant = [f for f in files if f in inst_files or dep_dir in f.parents]
        words = set(re.findall(r"\b[A-Za-z_]\w*\b", "\n".join(_read_fpp_code(f) for f in relevant)
                               + "\n".join(c for i in dep.instances.values() for c in i.phase_code.values())))
        cfg_files = [f for f in cfg_files
                     if any(n in dep.constants or _owner_word(n) in words for n in ld.config_constants(f))]
    for f in cfg_files:
        for name in ld.config_constants(f):
            if name in dep.constants:
                continue
            v = ld.lookup_int(name)
            src = ld.constant_source(name, registry) if v is not None else None
            if src and Path(src["file"]).resolve() == f.resolve():
                dep.constants[name] = v
                dep.config_sources[name] = _displayed(src, layout)

    dep.config_modules = [
        {"dir": display_path(m["dir"], layout), "tier": m["tier"], "how": m["how"],
         "files": [{"name": f["name"], "display": display_path(f["path"], layout), "override": f["override"], "used": f["used"],
                    "replaced_by": f["replaced_by"] and display_path(f["replaced_by"], layout)} for f in m["files"]]}
        for m in registry.by_module()]

    # ---------------------------------------------------------------- connections
    from_nums = _safe_map(lambda: top.from_port_number_map)
    to_nums = _safe_map(lambda: top.to_port_number_map)
    for graph, conns in top.connection_map.items():
        for c in conns:
            src_ep = _underlying(c.from_)
            dst_ep = _underlying(c.to)
            src_pi = src_ep.port.port_instance
            dst_pi = dst_ep.port.port_instance
            src_name = src_ep.port.interface_instance.qualified_name
            dst_name = dst_ep.port.interface_instance.qualified_name
            dkind, qfull, _ = ld.port_kind(dst_pi)
            dep.connections.append(
                Connection(
                    src=src_name,
                    src_port=src_pi.unqualified_name,
                    src_index=_num(c.from_, from_nums.get(c)),
                    dst=dst_name,
                    dst_port=dst_pi.unqualified_name,
                    dst_index=_num(c.to, to_nums.get(c)),
                    port_type=ld.port_type_name(dst_pi) if type(dst_pi).__name__ != "Special" else ld.port_type_name(src_pi),
                    dst_kind=dkind,
                    queue_full=qfull,
                    graph=graph,
                    pattern=graph in PATTERN_GRAPHS,
                    carries_buffer=ld.port_carries_buffer(dst_pi) or ld.port_carries_buffer(src_pi),
                )
            )

    # ---------------------------------------------------------------- C++ calls (configure/setup/...)
    for inst in dep.instances.values():
        code = "\n".join(inst.phase_code.values())
        calls: dict[str, list[list[str]]] = {}
        for method in ("configure", "setup", "allocateQueue", "configureRecv", "configureSend", "open", "startTimer", "start"):
            found = cppexpr.find_calls(code, inst.name.replace(".", "::"), method) + cppexpr.find_calls(cpp_text, inst.name.replace(".", "::"), method)
            if found:
                calls[method] = found
        scopes = cppexpr.using_namespaces(code) + _scopes_for(inst.name)
        inst.settings["scopes"] = scopes
        if calls:
            inst.settings["calls"] = calls
            res = _with_cpp_consts(ld.resolver(scopes), cppexpr.extract_cpp_consts(cpp_text + "\n" + code))
            resolved = {}
            for arglists in calls.values():
                for args in arglists:
                    for arg in args:
                        v = cppexpr.evaluate(arg, res)
                        if v is not None:
                            resolved[arg] = v
            inst.settings["resolved_args"] = resolved
            _driver_thread(inst, res)
    for struct in ("Svc.FprimeProtocol.FrameHeader", "Svc.FprimeProtocol.FrameTrailer", "FwSizeStoreType"):
        size = ld.alias_size(struct, -1)
        if size >= 0:
            dep.constants[struct + ".SIZE"] = size

    dep.pools = [_buffer_pool(ld, dep, inst, cpp_text) for inst in dep.by_component("Svc.BufferManager")]
    dep.comqueues = [_comqueue(ld, dep, inst) for inst in dep.by_component("Svc.ComQueue")]
    dep.rate_groups = _rate_groups(ld, dep, cpp_text)

    # telemetry packet sets
    try:
        for d in ld.a.dictionary_map.values():
            for name, ps in d.tlm_packet_set_map.items():
                dep.tlm_packet_sets[name] = len(ps.packet_map)
                header = ld.alias_size("FwPacketDescriptorType", 2) + ld.alias_size("FwTlmPacketizeIdType", 2) + TIME_SIZE
                for key, pkt in ps.packet_map.items():
                    size, unknown = header, 0
                    members = list(pkt.member_id_list)
                    for cid in members:
                        ent = d.tlm_channel_entry_map.get(cid)
                        ch = getattr(ent, "tlm_channel", None)
                        if ch is None:
                            unknown += 1
                            continue
                        size += ld.channel_value_size(getattr(ch, "channel_type", None))
                    dep.tlm_packets.append({"set": name, "name": str(getattr(pkt, "name", key)), "size": size,
                                            "channels": len(members), "unknown": unknown})
    except Exception:
        pass

    dep.notes += ld.notes
    return dep


# ---------------------------------------------------------------------- helpers
def _safe_map(fn):
    try:
        return dict(fn())
    except Exception:
        return {}


def _underlying(ep):
    try:
        u = ep.underlying_endpoint
        return u if u is not None else ep
    except Exception:
        return ep


def _num(ep, mapped):
    if mapped is not None:
        return int(mapped)
    try:
        n = ep.port_number
        return None if n is None else int(n)
    except Exception:
        return None


def _scopes_for(qualified: str) -> list[str]:
    parts = qualified.split(".")[:-1]
    return [".".join(parts[: i + 1]) for i in range(len(parts))][::-1]


def _select_topology(model, layout: ProjectLayout, name: Optional[str]):
    a = model.analysis
    tops = list(a.topology_map.values())
    if name:
        for t in tops:
            if t.qualified_name == name or t.qualified_name.split(".")[-1] == name:
                return t
        raise FppError(f"Topology '{name}' not found. Available: {', '.join(sorted(t.qualified_name for t in tops))}")
    imported: set[str] = set()
    for t in tops:
        for s in t.imported_topology_symbols:
            imported.add(s.qualified_name)
    dep = str(layout.deployment_dir)
    roots = [t for t in tops if t.qualified_name not in imported]
    local = []
    for t in roots:
        try:
            if t.node.location.uri.startswith(dep):
                local.append(t)
        except Exception:
            pass
    cands = local or roots
    if len(cands) == 1:
        return cands[0]
    # Prefer the topology of an FPP system, then the largest.
    systems = {s.topology.qualified_name for s in a.system_map.values()} if a.system_map else set()
    sys_c = [t for t in cands if t.qualified_name in systems]
    if len(sys_c) == 1:
        return sys_c[0]
    if not cands:
        raise FppError("No topology found in the FPP sources")
    best = max(cands, key=lambda t: len(t.component_instance_map))
    return best


def _fill_component(ld: _Loader, inst: Instance, comp, enum_size: int, index_size: int, chan_id_size: int, opcode_size: int) -> None:
    sizes = []
    for name, pi in comp.port_map.items():
        cls = type(pi).__name__
        if cls == "Internal":
            s = ld.params_size(pi.node.params)
            inst.async_ports.append(AsyncPort(name, "internal", "internal", 1, _enum_name(pi.queue_full), pi.priority, s))
            sizes.append(s)
        elif pi.is_async_input:
            kind, qfull, prio = ld.port_kind(pi)
            d = getattr(pi.type, "definition", None)
            s = ld.params_size(d.params) if d is not None else ld.lookup_int("FW_COM_BUFFER_MAX_SIZE")
            ptype = ld.port_type_name(pi)
            inst.async_ports.append(AsyncPort(name, "general" if cls == "General" else "special", ptype, getattr(pi, "size", 1), qfull or "assert", prio, s))
            sizes.append(s)
    # State machine signals are queued on the component's queue
    sms = getattr(comp, "state_machine_instance_map", {}) or {}
    if sms:
        sig = ld.lookup_int("FW_SM_SIGNAL_BUFFER_MAX_SIZE")
        s = None if sig is None else sig + 2 + 2 * enum_size
        inst.async_ports.append(AsyncPort("(state machine signals)", "internal", "internal", len(sms), "assert", None, s))
        sizes.append(s)
    # Commands
    max_cmd = 0
    for cmd in comp.command_map.values():
        inst.n_commands += 1
        node = getattr(cmd, "node", None)
        params = getattr(node, "params", []) if node is not None else []
        s = ld.params_size(params) or 0
        max_cmd = max(max_cmd, s)
        if getattr(cmd, "is_async", False):
            inst.n_async_commands += 1
    inst.max_command_args = max_cmd
    if inst.n_async_commands:
        cmd_buf = ld.lookup_int("FW_CMD_ARG_BUFFER_MAX_SIZE")
        s = None if cmd_buf is None else opcode_size + 4 + cmd_buf + 2
        inst.async_ports.append(AsyncPort("(async commands)", "command", "Fw.Cmd", 1, "assert", None, s))
        sizes.append(s)
    # Telemetry
    max_ch = 0
    for ch in comp.tlm_channel_map.values():
        gate = CONFIG_GATED_CHANNELS.get((inst.component, getattr(ch, "name", None) or getattr(getattr(ch, "node", None), "name", "")))
        if gate is not None and ld.lookup_int(gate) == 0:
            continue
        inst.n_channels += 1
        s = ld.channel_value_size(getattr(ch, "channel_type", None))
        max_ch = max(max_ch, s)
        inst.tlm_bytes += chan_id_size + TIME_SIZE + s
    inst.max_channel_size = max_ch
    # Events
    max_ev = 0
    for ev in comp.event_map.values():
        inst.n_events += 1
        node = getattr(ev, "node", None)
        s = ld.params_size(getattr(node, "params", []), ld.lookup_int("FW_LOG_STRING_MAX_SIZE")) or 0
        max_ev = max(max_ev, s)
    inst.max_event_args = max_ev
    inst.n_containers = len(getattr(comp, "container_map", None) or {})
    # Params
    max_p = 0
    for local_id, p in comp.param_map.items():
        inst.n_params += 1
        t = getattr(p, "param_type", None) or getattr(p, "type", None)
        size = ld.type_size(t)
        psize = size or 0
        max_p = max(max_p, psize)
        external = bool(getattr(p, "is_external", False))
        if not external:
            inst.param_sizes.append(psize)
        pid = inst.base_id + local_id if inst.base_id is not None and isinstance(local_id, int) else None
        name = getattr(p, "name", None) or getattr(getattr(p, "node", None), "name", "?")
        inst.params.append(ParamInfo(name, pid, ld.type_label(t), size, external))
    inst.max_param_size = max_p
    if inst.kind in ("active", "queued"):
        known = [s for s in sizes if s is not None]
        inst.msg_size = (max(known) if known else 0) + enum_size + index_size
        if any(s is None for s in sizes):
            inst.settings["msg_size_partial"] = True


# Passive drivers that run their own thread: argument positions of (priority, cpu, stack size) in their start() call.
DRIVER_THREAD_ARGS = {
    "Drv.PosixUartDriver": (0, 2, 1),
    "VxWorksDrv.VxWorksUartDriver": (0, 2, 1),
    "Drv.TcpClient": (1, 3, 2),
    "Drv.TcpServer": (1, 3, 2),
    "Drv.Udp": (1, 3, 2),
}


def _driver_thread(inst: Instance, res: Callable[[str], Optional[int]]) -> None:
    """Record a driver's read thread (priority, cpu, stack) from its start() call.

    ``stack`` is None when the call leaves it out or passes ``Os::Task::TASK_DEFAULT`` (the OS default stack), and
    ``stack_expr`` keeps the argument as written when it could not be evaluated.
    """
    spec = DRIVER_THREAD_ARGS.get(inst.component)
    calls = inst.settings.get("calls", {}).get("start")
    if inst.kind != "passive" or spec is None or not calls:
        return
    args = calls[0]
    prio = cppexpr.evaluate(args[spec[0]], res) if len(args) > spec[0] else None
    cpu = cppexpr.evaluate(args[spec[1]], res) if len(args) > spec[1] else None
    stack_arg = args[spec[2]].strip() if len(args) > spec[2] else ""
    default = not stack_arg or stack_arg.replace("::", ".").endswith("TASK_DEFAULT")
    stack = None if default else cppexpr.evaluate(stack_arg, res)
    inst.settings["thread"] = {"priority": prio, "cpu": cpu if cpu is not None and cpu >= 0 else None,
                               "stack": stack if stack and stack > 0 else None, "stack_default": default,
                               "stack_expr": None if default or stack else stack_arg}


def _buffer_forwards(ld: _Loader, comp, cache: dict[str, dict[str, list[str]]]) -> dict[str, list[str]]:
    """{buffer input port: output ports its handler passes the buffer to}, from the C++ next to the component's .fpp."""
    key = comp.symbol.qualified_name
    if key in cache:
        return cache[key]
    out: dict[str, list[str]] = {}
    try:
        src_dir = Path(comp.node.location.uri).parent
        code = "\n".join(p.read_text(errors="ignore") for p in sorted(src_dir.glob("*.cpp")))
    except Exception:
        code = ""
    if code:
        short = key.split(".")[-1]
        for name, pi in comp.port_map.items():
            if type(pi).__name__ == "General" and ld.port_kind(pi)[0] in ("async", "sync", "guarded") and ld.port_carries_buffer(pi):
                fw = cppexpr.buffer_forwards(code, short, name)
                if fw is not None:
                    out[name] = fw
    cache[key] = out
    return out


DP_HASH_SIZE = 4  # CRC32 digest, F´'s default HASH_DIGEST_LENGTH


def _dp_packet_overhead(ld: _Loader) -> Optional[int]:
    """Fw::DpContainer header plus header and data hashes: packet size minus data size."""
    user = ld.lookup_int("Fw.DpCfg.CONTAINER_USER_DATA_SIZE")
    if user is None:
        return None
    sizes = [ld.alias_size(t, -1) for t in ("FwPacketDescriptorType", "FwDpIdType", "FwDpPriorityType", "Fw.DpCfg.ProcType",
                                            "Fw.DpState", "FwSizeStoreType")]
    if min(sizes) < 0:
        return None
    return sum(sizes) + TIME_SIZE + user + 2 * DP_HASH_SIZE


def _with_cpp_consts(base_res: Callable[[str], Optional[int]], cpp_consts: dict[str, str]) -> Callable[[str], Optional[int]]:
    """Fall back to constants defined in the topology C++ (``static const U32 X = 1024;``)."""
    def res(name: str) -> Optional[int]:
        v = base_res(name)
        if v is None and name.split(".")[-1] in cpp_consts:
            v = cppexpr.evaluate(cpp_consts[name.split(".")[-1]], base_res)
        return v

    return res


def _buffer_pool(ld: _Loader, dep: Deployment, inst: Instance, cpp_text: str) -> BufferPool:
    pool = BufferPool(instance=inst.name)
    code = "\n".join(inst.phase_code.values())
    scopes = inst.settings.get("scopes", [])
    raw = cppexpr.extract_bins(code)
    if not raw:
        # Older style: bins set in the topology .cpp, passed to <inst>.setup(..., binsVar)
        for args in inst.settings.get("calls", {}).get("setup", []):
            if args:
                last = args[-1].split("::")[-1].strip("&* ")
                var = last.split(".")[-1]
                sub = "\n".join(line for line in cpp_text.splitlines() if var in line)
                inits = cppexpr.extract_bin_initializers(cpp_text)
                raw = cppexpr.extract_bins(sub) or inits.get(var, {}) or inits.get(last, {})
                if raw:
                    break
    res = _with_cpp_consts(ld.resolver(scopes), cppexpr.extract_cpp_consts(cpp_text + "\n" + code))
    overhead = _dp_packet_overhead(ld)
    if overhead is not None:
        base_res = res

        def res(name: str) -> Optional[int]:
            if name.replace("::", ".").endswith("DpContainer.MIN_PACKET_SIZE"):
                return overhead
            return base_res(name)

    indexed = []
    for idx_expr, fields in raw.items():
        idx = cppexpr.evaluate(idx_expr, res)
        size_e, count_e = fields.get("bufferSize", ""), fields.get("numBuffers", "")
        b = BufferBin(cppexpr.evaluate(size_e, res), cppexpr.evaluate(count_e, res), size_e, count_e)
        if (size_e and b.size is None) or (count_e and b.count is None):
            pool.notes.append(f"Could not evaluate bin [{idx_expr}]: bufferSize={size_e!r} numBuffers={count_e!r}")
        indexed.append((idx if idx is not None else 999, b))
    indexed.sort(key=lambda x: x[0])
    pool.bins = [b for _, b in indexed if (b.size or 0) > 0 or (b.count or 0) > 0 or b.size is None]
    if not raw:
        pool.notes.append("No BufferBins configuration found in phase code or deployment C++")
    pool.allocators = sorted({c.src for c in dep.connections_into(inst.name, "bufferGetCallee")})
    pool.returners = sorted({c.src for c in dep.connections_into(inst.name, "bufferSendIn")})
    return pool


def _comqueue(ld: _Loader, dep: Deployment, inst: Instance) -> ComQueueConfig:
    cfg = ComQueueConfig(instance=inst.name)
    code = "\n".join(inst.phase_code.values())
    base_res = ld.resolver(inst.settings.get("scopes", []))
    n_com = dep.constants.get("ComQueueComPorts")
    n_buf = dep.constants.get("ComQueueBufferPorts")

    def res(name: str) -> Optional[int]:
        v = base_res(name)
        if v is None:
            if name.endswith("ComQueue.COM_PORT_COUNT"):
                return n_com
            if name.endswith("ComQueue.BUFFER_PORT_COUNT"):
                return n_buf
        return v

    raw = cppexpr.extract_entries(cppexpr.expand_entry_code(code, res))
    entries: dict[int, ComQueueEntry] = {}
    for idx_expr, fields in raw.items():
        idx = cppexpr.evaluate(idx_expr, res)
        if idx is None:
            cfg.notes.append(f"Could not evaluate ComQueue table index {idx_expr!r}")
            continue
        port, pidx = ("comPacketQueueIn", idx) if (n_com is None or idx < n_com) else ("bufferQueueIn", idx - n_com)
        entries[idx] = ComQueueEntry(idx, port, pidx, cppexpr.evaluate(fields.get("depth", ""), res), cppexpr.evaluate(fields.get("priority", ""), res))
        if fields.get("depth") and entries[idx].depth is None:
            cfg.notes.append(f"Could not evaluate depth {fields['depth']!r}")
    # Connected ports without a table entry
    for c in dep.connections_into(inst.name):
        if c.dst_port not in ("comPacketQueueIn", "bufferQueueIn") or c.dst_index is None:
            continue
        idx = c.dst_index if c.dst_port == "comPacketQueueIn" else (n_com or 0) + c.dst_index
        e = entries.get(idx)
        if e is None:
            e = entries[idx] = ComQueueEntry(idx, c.dst_port, c.dst_index, None, None)
        e.sources.append(c.src)
    if not raw:
        cfg.notes.append("No QueueConfigurationTable entries found in phase code")
    cfg.entries = [entries[k] for k in sorted(entries)]
    if n_buf is not None:
        cfg.notes += []
    return cfg


def _rate_groups(ld: _Loader, dep: Deployment, cpp_text: str) -> list[RateGroup]:
    divider_sets = cppexpr.extract_divider_sets(cpp_text)
    for inst in dep.by_component("Svc.RateGroupDriver"):
        divider_sets.update(cppexpr.extract_divider_sets("\n".join(inst.phase_code.values())))
    driver_set: dict[str, list[tuple[str, str]]] = {}
    for drv in dep.by_component("Svc.RateGroupDriver"):
        for args in drv.settings.get("calls", {}).get("configure", []):
            if args:
                name = args[0].split("::")[-1].strip("&* ")
                if name in divider_sets:
                    driver_set[drv.name] = divider_sets[name]
        if drv.name not in driver_set and len(divider_sets) == 1:
            driver_set[drv.name] = next(iter(divider_sets.values()))
    out = []
    for inst in dep.by_component("Svc.ActiveRateGroup", "Svc.PassiveRateGroup"):
        rg = RateGroup(inst.name, inst.component, None, None, None, None, inst.priority)
        for c in dep.connections_into(inst.name, "CycleIn"):
            src = dep.instances.get(c.src)
            if src is not None and src.component == "Svc.RateGroupDriver":
                rg.driver, rg.driver_index = c.src, c.src_index
                pairs = driver_set.get(c.src)
                if pairs and c.src_index is not None and c.src_index < len(pairs):
                    rg.divider = cppexpr.evaluate(pairs[c.src_index][0], ld.resolver([]))
            elif src is not None:
                rg.driver = c.src
                rg.divider = 1
        rg.members = [(c.dst, c.dst_port) for c in sorted(dep.connections_from(inst.name, "RateGroupMemberOut"), key=lambda c: c.src_index or 0)]
        out.append(rg)
    if out and not divider_sets:
        dep.notes.append("No RateGroupDriver DividerSet found in deployment C++; rate group dividers unknown")
    return out


def round_up(n: float, step: int) -> int:
    return int(math.ceil(n / step) * step)
