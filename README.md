# fprime-sizer

A sizing analyzer for **F´ (F Prime) v4.x** deployments. It reads a deployment's FPP model, phase code and
config headers, and checks the size settings that are easy to get wrong:

- message queue depths of active/queued components
- BufferManager bins (buffer size and count) against what connected clients request
- ComQueue entry depths
- framework tables (command dispatch, sequencer, TlmChan hash buckets, PrmDb, `FW_*_BUFFER_MAX_SIZE`)
- rate group priorities and timing
- thread stack sizes: OS defaults, POSIX rounding, and measured use when you supply it

It suggests a size for each setting and estimates the deployment's RAM, optionally against a RAM budget. It can also take **runtime telemetry** from a
GDS log (high-water marks, drops, cycle slips) to confirm or tighten those suggestions, and the GDS **event log**, whose warnings
(failed buffer allocations, queue overflows, full tables, late health pings) show which limits a real run actually hit.

Output formats: a terminal summary, JSON (for CI), and a self-contained, offline **interactive HTML report**. The report has a
topology graph, a Paths view that lays out one uplink, downlink, buffer, message or rate group route at a time (or a wiring trace from any instance), queue, buffer-pool, ComQueue and
rate-group views, a memory breakdown and all findings.

**[User guide and live demo reports](https://vincewoo.github.io/fprime-sizer/)** (GitHub Pages).

See [`examples/ref-report.html`](examples/ref-report.html) (F´'s upstream `Ref` deployment) and
[`examples/ref-undersized-report.html`](examples/ref-undersized-report.html). The second one is `Ref` with deliberate sizing
mistakes, analyzed together with **synthetic** telemetry and GDS events ([`examples/synthetic-channel.log`](examples/synthetic-channel.log),
[`examples/synthetic-event.log`](examples/synthetic-event.log), made up for the demo). `python examples/make_examples.py <fprime-checkout>` regenerates both.

## Install

```bash
pip install .
```

Requires Python ≥ 3.10. The FPP model is read with the native `fprime-fpp-python` bindings (the same analyzer F´ v4 builds
with), so **no Java and no `fprime-util generate` build step** are needed.

## Usage

```bash
fprime-sizer analyze path/to/MyDeployment --html report.html
```

The F´ framework, project root, config directory and libraries are discovered from the project's `settings.ini`. Override
them with `--fprime-root`, `--project-root`, `--config-dir` and `--lib`.

Config values are resolved like the F´ build does: only files listed by `register_fprime_config` count, and a
`CONFIGURATION_OVERRIDES` file replaces the same-named default as a whole (last registration wins: platform → framework →
libraries → project). Subtopology configs (`<Name>Config.fpp`) and project or deployment config modules (e.g.
`<Deployment>/project/config`) follow the same rules. The report and `-v` output show each value's defining file and line
and the defaults it overrides, where each instance's queue depth, stack size and priority come from, and every config
module found. The report's config table can be filtered by name, file or value, or narrowed to the values an override actually changed.

With a configured build directory (`fprime-util generate`; found automatically as `build-fprime-automatic-<toolchain>`,
or passed with `--build-dir`), the configuration files and the topology's FPP file list are taken from what the build
used. Values are still shown at the source file they were copied from. Where the build used a different file than the
source-tree resolution predicts (K001), or a configuration file was edited since the build was configured (K002), the
analysis reports it and uses what was built.

| Option | Meaning |
|---|---|
| `--topology NAME` | Topology to analyze (default: the deployment's top-level topology) |
| `-t, --telemetry PATH` | GDS `channel.log`, a CSV export, or a log directory (repeatable). A directory's `event.log` is read too |
| `-e, --events PATH` | GDS `event.log`, a CSV export, or a log directory (repeatable) |
| `--hints FILE` | TOML hints file (see below) |
| `--margin X` | Safety factor applied to estimates (default 1.25) |
| `--ram-budget SIZE` | RAM the target has for the sized resources (`512K`, `2MiB`, bytes): over it is an error (M014), within 10 % a warning (M015) |
| `--base-rate-hz HZ` | Rate of the rate-group driver's input tick (enables timing checks) |
| `--html FILE` / `--json FILE` | Write the HTML report / JSON results |
| `--build-dir DIR` | Configured F´ build directory: read configuration and FPP inputs as built (default: the project's `build-fprime-automatic-<toolchain>`, if present) |
| `--no-build-dir` | Analyze the source tree only, even if a build directory exists |
| `--exclude DIR`, `--fpp FILE` | Leave out FPP sources / add extra ones |
| `--no-prune` | Analyze every `.fpp` file found. By default, files the deployment never references are skipped, since unused library files often clash |
| `--no-provenance` | Do not record the git commit, tag and uncommitted edits of the sources read |
| `--baseline FILE` | Compare with an earlier `--json` output or `--html` report: marks new, changed, worse and resolved findings |
| `--fail-on error\|warning\|never` | Exit code policy for CI (default `error`); with `--baseline`, only new or worsened findings count |
| `-v` / `-q` | Print sizing tables too / print the summary only |

Exit codes: `0` OK; `1` findings at or above `--fail-on`; `2` the model could not be loaded.

### Telemetry

Pass the GDS log directory (it looks for `**/channel.log` and `*channel*.csv`) or individual files. The plain format
(`TIME: Instance.Channel = value`), the verbose format and CSV are all read. For each channel it keeps the maximum
(element-wise for arrays) and the last value. The analysis uses these channels:

- BufferManager: `HiBuffs`, `NoBuffs`, `EmptyBuffs`, `TotalBuffs`, `CurrBuffs`
- ComQueue: `comQueueDepth`, `buffQueueDepth`, `*IngressDropped`, `*ManagedDropped`
- ActiveRateGroup: `RgMaxTime`, `RgCycleSlips`

Telemetry from a short or quiet run understates the worst case. Use logs from stressful operations (file downlink,
sequences, fault responses).

### Event logs

GDS writes events to `event.log` next to `channel.log`, so `--telemetry logs/` reads both; `--events` takes event logs on
their own. All four GDS layouts are read (plain, `--verbose`, `--csv` and both). A warning event means a limit was hit
during the run, so each known one becomes a finding (E001–E012) and is attached to the findings that predicted it: a
B003 "too few buffers" warning on a pool that also logged `NoBuffsAvailable` shows `static+events` and lists the events.

| Event | Rule | What it means |
|---|---|---|
| BufferManager `NoBuffsAvailable` | E001 | No free buffer for a request. The logged size tells whether the bin is too small or has too few buffers |
| BufferManager `NullEmptyBuffer` | E002 | A client returned a null buffer: usually an unchecked failed allocation |
| a pool client's `NoBufferAvailable`, `NoBuffers`, `BufferAllocationFailed` | E003 | The client got no buffer from its pool and dropped data |
| ComQueue `QueueOverflow` | E004 | The entry for that queue type and index overflowed |
| BufferAccumulator `BA_QueueFull` | E005 | The accumulator's buffer queue was full |
| CmdDispatcher `TooManyCommands` | E006 | `CMD_DISPATCHER_SEQUENCER_TABLE_SIZE` was too small for the commands in flight |
| TlmChan `TlmChanBucketPoolExhausted` / `TlmChanEpochProcessingCapReached` | E007 / E008 | `TLMCHAN_HASH_BUCKETS` / `TLMCHAN_MAX_ENTRIES_PER_RUN` reached |
| PrmDb `PrmDbFull` | E009 | `PRMDB_NUM_DB_ENTRIES` reached |
| ActiveRateGroup `RateGroupCycleSlip` | E010 | A rate group overran its period |
| Health `HLTH_PING_WARN` / `HLTH_PING_LATE` | E011 | The named instance answered its ping late, or not at all (the entry name is matched to the instance) |
| `AF_ASSERT_*` in a `*ComponentAc.cpp` with status 8 | E012 | An async queue was full on an `assert` port (`Os::Queue` `FULL`) |

Other warning and fatal events are listed in the report's "Warning events in the run" card (and by `-v`) without a
finding. Many F´ warning events are throttled, so counts undercount repeats.

### Hints file

```toml
margin = 1.25
base_rate_hz = 10
event_burst = 20        # events emitted back-to-back
burst_cycles = 2        # downlink cycles a ComQueue entry should absorb
ram_budget = "512 KiB"  # RAM for the sized resources (same as --ram-budget)
stack_margin = 2.0      # suggested stack = measured peak × this, rounded up to 4 KiB

[burst]                 # messages arriving at once on an async input port
"CdhCore.cmdDisp.seqCmdBuff" = 2

[alloc]                 # largest buffer (bytes) an allocator requests
"DataProducts.dpMgr" = 8192

[stack_used]            # measured peak stack use per thread (bytes, or K/M)
"Ref.cmdSeq" = "12K"

[ignore]
rules = ["Q002"]
targets = ["Ref.SG1"]
findings = ["Q005 Ref.comQueue"]   # one rule on one target
```

Every finding in the HTML report has a **Copy hint** button with a ready-made entry (`-v` prints them in the terminal).

## How sizes are estimated

**Queue burst model.** Each async input port contributes the number of messages that can arrive "at once":

- one per connected caller
- one per pinger for `Svc.Ping`
- one per command source for command responses
- one for async commands
- for ComQueue: packets per TlmChan/TlmPacketizer run, or the event burst

needed = sum of contributions; suggested = `nice(needed × margin)`. Message size = largest serialized argument size + port
index + header, so queue RAM ≈ depth × message size.

**Buffer pools.** Allocation sizes come from a per-component knowledge table, using arguments read from phase code and
deployment C++. Examples: `TcpClient.configure(..., buffer_size)`, the framer header + payload + trailer, FrameAccumulator,
GenericHub. BufferManager hands out the first bin with `size ≥ request`, so each client is mapped to its bin. Buffers in
flight are estimated from the queue depths along each client's buffer path.

Unknown values (unresolvable C++ expressions, allocators the tool doesn't know) are reported as such and can be supplied with
`[alloc]` hints. They never break the run.

## Rules

| ID | Severity | Check |
|---|---|---|
| Q001 | error/warning | Queue smaller than the burst model (error when an `assert` port is involved and the shortfall is large) |
| Q002 | info | Queue far larger than needed (≥ 4× suggested and ≥ 4 KiB wasted) |
| Q003 | info | Active/queued instance with no connected async inputs |
| Q004 | error | ComQueue's own message queue dropped messages (telemetry) |
| Q005 | warning | An `assert` queue that more buffers can reach than it holds: if the consumer falls behind, the queue overflows before the buffer pool runs out |
| Q006 | warning | An `assert` queue fed by a `GenericHub` can receive more messages from one link read than it holds (a `FrameAccumulator` releases every complete frame of a read at once) |
| B000 | info | Pool configuration notes (unresolved phase code etc.) |
| B001 | error | No bin large enough for a client's request |
| B002 | warning | Bins not sorted by size (smaller requests take large buffers) |
| B003 | warning/info | Estimated buffers in flight exceed the bin's count |
| B004 | info | Bins much larger than any request |
| B005 | info | Client's allocation size unknown |
| B006 | error | `NoBuffs` / `EmptyBuffs` > 0 in telemetry |
| B007 | warning | `HiBuffs` ≥ 90 % of the pool |
| B008 | info | Telemetry shows the pool can shrink |
| B009 | error | More bins than `BUFFERMGR_MAX_NUM_BINS` |
| C000 | info | ComQueue configuration notes |
| C001 | warning | Entry shallower than one burst × `burst_cycles` |
| C002 | error | Connected input with no configured depth |
| C003 | info | Depth configured for an unconnected input |
| C004 | info | Entry far deeper than needed |
| C005 | warning | Telemetry depth high-water close to the configured depth |
| C006 | error | Managed/ingress drops in telemetry |
| T001 | error/info | `CMD_DISPATCHER_DISPATCH_TABLE_SIZE` < number of opcodes (info when far oversized) |
| T002 | warning | `CMD_DISPATCHER_SEQUENCER_TABLE_SIZE` < command sources |
| T003 | error/warning/info | TlmChan hash buckets < channels (info when far oversized); warning when `TLMCHAN_MAX_ENTRIES_PER_RUN` defers channels |
| T004 | error/info | `PRMDB_NUM_DB_ENTRIES` < parameters (info when far oversized) |
| T005 | error | `FW_*_BUFFER_MAX_SIZE` smaller than the largest command, event, channel or parameter payload |
| R001 | warning | Rate-monotonic violation (a faster rate group has lower priority, or the same priority as a slower one on its core) |
| R002 | error | `RgCycleSlips` > 0 |
| R003 | warning/error | `RgMaxTime` ≥ 80 % of the period, error when it exceeds the period (needs `--base-rate-hz`) |
| M001 | error | A client allocates from a `StaticMemory` port index beyond `StaticMemoryAllocations` |
| M002 | error | Several clients share one `StaticMemory` block |
| M003 | error | A request larger than `STATIC_MEMORY_ALLOCATION_SIZE` |
| M004 | info | A `StaticMemory` client's request size is unknown |
| M005 | info | `StaticMemory` blocks much larger than any request |
| M006 | info | Unused `StaticMemory` blocks |
| M007 | error | A telemetry packet larger than `FW_COM_BUFFER_MAX_SIZE` |
| M008 | warning | A telemetry packet above 90 % of `FW_COM_BUFFER_MAX_SIZE` |
| M009 | error | More telemetry packets than the static packetizer's send ports |
| M010 | error | Parameters do not fit the `StaticPrmDb` store |
| M011 | warning | `StaticPrmDb` store above 90 % full |
| M012 | error | A parameter too large for `StaticPrmDb` records |
| M013 | info | Another `StaticPrmDb` record value size stores the parameters in less space |
| M014 | error | Estimated RAM above the budget (`--ram-budget` or `ram_budget`) |
| M015 | warning | Estimated RAM at or above 90 % of the budget |
| S001 | warning | A thread with no stack size (active component, or a driver thread started without one): it gets the OS default stack, which is not in the memory estimate |
| S002 | warning | A stack size that is not a multiple of the page size: `Os::Posix::Task` rounds it down (POSIX only) |
| S003 | warning | A stack at or below `PTHREAD_STACK_MIN` (16 KiB on glibc x86_64): it is raised to the minimum (POSIX only) |
| S004 | error | Measured stack use (`[stack_used]`) reaches the stack size |
| S005 | warning | Measured stack use at or above 80 % of the stack |
| S006 | info | Measured stack use at or below 25 % of the stack, and resizing saves at least 16 KiB |
| S007 | info | No stack is measured although stacks add up to 256 KiB or more; the hint lists every thread for `[stack_used]` |
| K001 | warning | The build directory used a different configuration file than the source-tree resolution picks |
| K002 | warning | A build-cache configuration copy matches none of its sources: the build is out of date |
| R004 | warning / info | A thread that is not a rate group can preempt a rate group on its core (warning), or shares its priority (info); includes driver threads started from C++ |
| E001 | error | BufferManager `NoBuffsAvailable` in the event log |
| E002 | warning | BufferManager `NullEmptyBuffer` in the event log |
| E003 | error | A pool client logged a failed allocation |
| E004 | error | ComQueue `QueueOverflow` in the event log |
| E005 | error | BufferAccumulator `BA_QueueFull` in the event log |
| E006 | error | CmdDispatcher `TooManyCommands` in the event log |
| E007 | error | TlmChan `TlmChanBucketPoolExhausted` in the event log |
| E008 | warning | TlmChan `TlmChanEpochProcessingCapReached` in the event log |
| E009 | error | PrmDb `PrmDbFull` in the event log |
| E010 | error | ActiveRateGroup `RateGroupCycleSlip` in the event log |
| E011 | warning / error | Health `HLTH_PING_WARN` (warning) or `HLTH_PING_LATE` (error) for an instance |
| E012 | error | A queue-full assert in generated component code (`AF_ASSERT_*`) |

## Limitations

- F´ v4.x only. Phase code and deployment C++ are read by pattern matching, not compiled. Unusual constructs come out as
  "unknown".
- Burst sizes are heuristics. Real worst cases depend on timing that static analysis can't see; use telemetry and hints.
- Generic components don't report queue high-water marks in standard telemetry, so their queue checks stay static.

## Development

```bash
pip install -e . pytest
```

```bash
pytest
```

```bash
FPRIME_ROOT=/path/to/fprime pytest tests/test_fprime_ref.py
```

The last command runs the integration test against upstream `Ref`.

### Documentation site

The user guide lives in `docs/` (plain HTML and CSS, no build step). The
[`Publish docs`](.github/workflows/pages.yml) workflow deploys it to GitHub Pages on every push to `main` that touches
`docs/`, `examples/` or `src/`, after regenerating the example reports from a pinned F´ commit with the current code.
To preview it locally:

```bash
scripts/build-site.sh
```

```bash
python -m http.server -d _site
```

Pass an F´ checkout to `scripts/build-site.sh` to regenerate the example reports as CI does.
`node scripts/docs-screenshots.js` refreshes the report screenshots in `docs/assets/img/` (needs Playwright).

Third-party JavaScript (Cytoscape.js, fcose, cose-base, layout-base; MIT) is vendored in
`src/fprime_sizer/report/static/`. See `THIRD_PARTY_LICENSES.txt` there.
