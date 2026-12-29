"""Plain data model of an F´ deployment, as far as sizing is concerned.

Everything the rules and reports consume lives here, so the FPP ingestion
(``fpp_loader``) is the only module that knows about the ``fpp`` bindings.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class AsyncPort:
    """An input that enqueues a message on the component's queue."""

    name: str
    kind: str  # "general", "internal", "command"
    port_type: str  # e.g. "Svc.Sched", "Fw.Com", "internal", "command"
    array_size: int = 1
    queue_full: str = "assert"  # assert | block | drop | hook
    priority: Optional[int] = None
    msg_size: Optional[int] = None  # serialized argument bytes, None if unknown


@dataclass
class ParamInfo:
    """One parameter of a component instance, with its serialized value size."""

    name: str  # parameter name, e.g. "GAINS"
    id: Optional[int]  # topology-wide id (instance base id + local id), None if unknown
    type: str  # FPP type, e.g. "U32", "App.Gains", "string size 40"
    bytes: Optional[int]  # serialized value size, None if unknown
    external: bool = False  # stored by the component, not by the parameter database


@dataclass
class Instance:
    name: str  # fully qualified, e.g. "ComCcsds.comQueue"
    component: str  # component type, e.g. "Svc.ComQueue"
    kind: str  # active | queued | passive
    group: str  # subtopology / module the instance belongs to
    queue_size: Optional[int] = None
    stack_size: Optional[int] = None
    priority: Optional[int] = None
    cpu: Optional[int] = None
    location: str = ""
    base_id: Optional[int] = None
    async_ports: list[AsyncPort] = field(default_factory=list)
    msg_size: Optional[int] = None  # estimated queue message size (bytes)
    n_commands: int = 0
    n_async_commands: int = 0
    n_channels: int = 0
    n_events: int = 0
    n_params: int = 0
    n_containers: int = 0  # data product containers the component can produce
    param_sizes: list[int] = field(default_factory=list)  # serialized size of each non-external parameter
    params: list[ParamInfo] = field(default_factory=list)  # every parameter, external ones included
    tlm_bytes: int = 0  # serialized bytes of all channels (id + time + value)
    max_event_args: int = 0
    max_channel_size: int = 0
    max_command_args: int = 0
    max_param_size: int = 0
    phase_code: dict[str, str] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    # Where queue_size / stack_size / priority / cpu / base_id come from: {key: constant name or None, file, line,
    # display, expr}. key names an entry of Deployment.config_sources (e.g. a subtopology's QueueSizes constant).
    size_sources: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def has_queue(self) -> bool:
        return self.kind in ("active", "queued")

    @property
    def short(self) -> str:
        return self.name.split(".")[-1]


@dataclass
class Connection:
    src: str
    src_port: str
    src_index: Optional[int]
    dst: str
    dst_port: str
    dst_index: Optional[int]
    port_type: str
    dst_kind: str  # async | sync | guarded | output | internal | unknown
    queue_full: Optional[str]
    graph: str
    pattern: bool  # framework pattern wiring (command/event/telemetry/...)
    carries_buffer: bool


@dataclass
class BufferBin:
    size: Optional[int]
    count: Optional[int]
    size_expr: str = ""
    count_expr: str = ""


@dataclass
class BufferPool:
    instance: str
    bins: list[BufferBin] = field(default_factory=list)
    allocators: list[str] = field(default_factory=list)  # instances calling bufferGetCallee
    returners: list[str] = field(default_factory=list)  # instances calling bufferSendIn
    notes: list[str] = field(default_factory=list)


@dataclass
class ComQueueEntry:
    index: int  # index into the configuration table
    port: str  # comPacketQueueIn | bufferQueueIn
    port_index: int
    depth: Optional[int]
    priority: Optional[int]
    sources: list[str] = field(default_factory=list)


@dataclass
class ComQueueConfig:
    instance: str
    entries: list[ComQueueEntry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class RateGroup:
    instance: str
    component: str
    driver: Optional[str]
    driver_index: Optional[int]
    divider: Optional[int]
    rate_hz: Optional[float]
    priority: Optional[int]
    members: list[tuple[str, str]] = field(default_factory=list)  # (instance, port)


@dataclass
class Deployment:
    name: str
    topology: str
    deployment_dir: str
    fprime_root: Optional[str]
    instances: dict[str, Instance] = field(default_factory=dict)
    connections: list[Connection] = field(default_factory=list)
    constants: dict[str, Any] = field(default_factory=dict)  # FPP constants of interest
    config: dict[str, int] = field(default_factory=dict)  # C++ config header values
    # Where each value in ``constants`` and ``config`` is defined, as the F´ build resolves overrides:
    # {kind: header|fpp, file, line, display, expr, overrides: [{file, line, display, expr, value}], also: [display]}
    config_sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    pools: list[BufferPool] = field(default_factory=list)
    comqueues: list[ComQueueConfig] = field(default_factory=list)
    rate_groups: list[RateGroup] = field(default_factory=list)
    base_rate_hz: Optional[float] = None
    base_rate_assumed: bool = True
    base_rate_inferred: bool = False
    toolchain: Optional[str] = None
    tlm_packet_sets: dict[str, int] = field(default_factory=dict)  # set name -> #packets
    tlm_packets: list[dict[str, Any]] = field(default_factory=list)  # {set, name, size, channels, unknown}
    notes: list[str] = field(default_factory=list)  # ingestion caveats
    # Every configuration module found ({dir, tier, how, files: [{name, display, override, used, replaced_by}]})
    config_modules: list[dict[str, Any]] = field(default_factory=list)
    build_dir: Optional[str] = None  # configured F´ build directory the inputs were read from
    # Configuration files where the build directory and the source-tree resolution differ (see build_dir.reconcile)
    build_checks: list[dict[str, Any]] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)  # every source file the analysis read
    provenance: dict[str, Any] = field(default_factory=dict)  # git state of those files (see provenance.py)
    fpp_files: int = 0

    def connections_into(self, inst: str, port: Optional[str] = None) -> list[Connection]:
        return [c for c in self.connections if c.dst == inst and (port is None or c.dst_port == port)]

    def connections_from(self, inst: str, port: Optional[str] = None) -> list[Connection]:
        return [c for c in self.connections if c.src == inst and (port is None or c.src_port == port)]

    def by_component(self, *components: str) -> list[Instance]:
        return [i for i in self.instances.values() if i.component in components]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


SEVERITIES = ("error", "warning", "info")


@dataclass
class Finding:
    rule: str
    severity: str  # error | warning | info
    category: str  # queue | buffer | comqueue | table | rategroup | config
    target: str  # instance name or config key
    title: str
    message: str
    current: Optional[Any] = None
    suggested: Optional[Any] = None
    unit: str = ""
    rationale: str = ""
    evidence: str = "static"  # static | telemetry | events | measured (hints), joined with "+" when several
    hint: str = ""  # ready-to-paste hints-file TOML that answers or accepts this finding
    # The parts of the target this finding is about: allocator instances of a buffer pool, or "port[index]"
    # entries of a ComQueue. Empty means the whole target. Used to place findings on paths.
    scope: list[str] = field(default_factory=list)
    # Config values the finding is about and where the build takes each from: {key, value, file, line, display, expr,
    # overrides}. Lets a reader check that the analysis and the deployment's build read the same definition.
    config_refs: list[dict[str, Any]] = field(default_factory=list)
    # GDS events seen in the run that back the finding up: {name, severity, count, first, last, message}.
    events: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class SizingItem:
    """One sized thing shown in the report tables, problem or not."""

    category: str  # queue | buffer-bin | buffer-pool | comqueue | table | stack
    target: str  # instance / config key
    label: str  # human description of the item
    current: Optional[int]
    needed: Optional[float]  # estimated requirement (before margin), None if unknown
    suggested: Optional[int]
    unit: str = ""
    basis: str = ""  # how "needed" was computed
    status: str = "ok"  # ok | low | high | unknown
    memory_current: Optional[int] = None  # bytes
    memory_suggested: Optional[int] = None
    observed: Optional[float] = None  # telemetry high-water, if any
    group: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
