# Design: a "Paths" view for the HTML report

Status: phases 1 to 3 built (`src/fprime_sizer/paths.py`, the Paths tab in the report).

What phase 1 does differently from the text below:

- Uplink and downlink paths follow the link's **data**, not one buffer: a framer or deframer that copies into a new
  buffer still continues the path. Buffer paths ("Buffers from *pool*") are listed separately, one per route of each
  allocator, so the uplink appears both as one data path and as two buffer routes (driver → frameAccumulator,
  frameAccumulator → fileUplink). The ownership tracks of phase 2 would merge them.
- Findings are placed with a new `Finding.scope` (the allocators or ComQueue entries a pool or ComQueue finding is
  about) instead of a list of path ids, because the paths are built after the rules run.
- `knowledge.DATA_FLOWS` covers ComStub, whose `dataIn` handler passes the buffer to a helper that the C++ reader
  cannot follow.
- The first path shown is the one with the worst finding and, among those, the most findings.

What phase 2 does differently:

- Ownership tracks are computed for every path (`tracks` in the JSON), not only for buffer paths. A track ends where a
  stage allocates, copies (`BUFFER_CONSUMERS`), does not pass the buffer to the next connection according to its
  handler, or sends on a connection that carries no buffer. Buffers an instance owns itself (ComQueue, ComAggregator,
  the framer) get gray tracks, and their returns end at the owner.
- Return legs use the knowledge table too: `DATA_FLOWS` gained DpManager, BufferAccumulator and DpWriter, whose
  handlers copy or queue the buffer. With them every return in Ref reaches its pool or owner. The walk prefers a return
  to the previous stage, steps back to the caller after a synchronous send, and falls back to a buffer handed back on
  another port (a data product producer's `productSendOut`).
- The budget strip is drawn per pool track, so the uplink shows the driver's read buffer and the frame buffer
  separately. On buffer paths it adds the allocator's other routes, to match B003.
- "Uplink paths from `_receive_chain`" was already covered by phase 1's data walk.

What phase 3 does differently:

- Message chains are only the async messages that no uplink, downlink or buffer path already shows, and they skip
  rate group and cycle ports. A chain that comes back to an earlier stage ends there with a `loop` (the connection and
  the stage it returns to), drawn as a ↻ line under the cards, instead of being cut at the depth limit.
- Rate groups are one path per member (driver → rate group → member), all sharing a root. Only one of them is
  `listed`: after sorting, the member path with the worst finding. The list shows it as the rate group at its rate;
  the other members are its ⑂ branches, three at a time and then a "more members" chip.
- Trace your own uses `knowledge.DATA_FLOWS` as well as the C++ forwards (the JSON now carries `data_flows`), so an
  upstream trace to FileUplink does not cross from the downlink into the uplink at ComStub. A trace's link
  (`#paths/trace:<dir>:<follow>:<start>:<n>`) runs the trace again; "Trace from here" in the topology side panel starts
  one. Depth limit 8, 40 routes.
- Baseline marks: a New or Worse badge on each finding flag in the cards, and one on a list entry when any finding on
  the path (or on any member of a rate group) is new or worse.
- Narrow layout (under 900 px): the lane is a column and the arrows point down; the buffer bars and returns are hidden
  (with a note), but a ↻ loop line still shows. Mockup: [`mockup.html`](mockup.html), static and hand-written from the data in
`examples/ref-undersized-report.html`. Open it in a browser.

## Problem

The Topology tab shows every instance and connection at once. It answers "what is wired to what", but not
the questions people actually ask when sizing:

- Where does a buffer from this pool go, and who holds it on the way?
- Which queues does a packet pass through between the radio and FileUplink, and what happens when each is full?
- Why does the report say 28 buffers can reach `fileUplink`?

Today the answer is spread across three tabs. In the Ref "undersized" example, the uplink chain alone produces
B001 and B006 (Buffer pools tab) and Q005 (Queues tab). The one place that links them, the "in flight:
frameAccumulator 1 + fileUplink queue 10" text, is a flattened string in a table cell.

## Idea

A **path** is one route a message or buffer takes through the topology, from where it starts (an allocator,
a producer, a link driver) to where it is consumed or returned. The Paths tab draws one path at a time as a
**left-to-right lane**: a card per instance, an arrow per connection. Only the sizing facts that matter
along that route are shown. Everything else is either a compact chip or hidden.

The key property: **the paths shown are the ones the analysis already walks to produce its findings.** The
view explains the numbers. It does not invent a second model of the topology.

## Kinds of path

| Kind | Starts at | Follows | Ends at | Source in `analysis.py` today |
|---|---|---|---|---|
| Buffer loop | each allocator of a `BufferManager` | buffer-carrying connections, `buffer_forwards` | the pool (return leg) | `buffer_path(strict=True)`, `buffers_held` |
| Downlink | each ComQueue entry's source | `comPacketQueueIn`/`bufferQueueIn` → `dataOut` chain | the link driver's `send` | `dep.comqueues` + the ComData chain |
| Uplink | the link driver's receive | `recv` → deframers → router/hub | each router/hub output | `_receive_chain` (walked backward today) |
| Message chain | any async output | async connections only | first instance with no async output | `queues()` burst model |
| Rate group | a rate group driver | `CycleOut` → `RateGroupMemberOut` | members | `dep.rate_groups` |

Phase 1 covers the first two: they carry most findings and already exist as walks.

## Layout (see the mockup)

**Left rail: path catalogue.** Every path found, grouped by kind, sorted by worst finding, with a status dot and
a one-line summary ("7 stages · commsBufferManager · 3 findings"). There is a filter box. Below it is
**Trace your own**: start at any instance, go downstream or upstream, and choose what to follow (buffers / async / sync).

**Header.** The path's title, the pool or queue it is about, and the tools: *Forward + return / Forward only*,
*Show in topology* (switches tab and highlights the path with the existing `faded`/`hl` classes), *Reverse*,
*Copy link* (`#paths/<id>`).

**Budget strip** ①. For buffer paths: the worst-case buffers in flight, as a stacked bar with one segment per
stage that holds buffers, against a line showing how many buffers in the pool fit the request. This is
`buffers_held`, drawn. For queue paths: the burst arriving at each queue against its depth.

**The lane.** One column per stage, one arrow column between stages. Five rows:

1. **Ownership tracks** ④. Which allocation is travelling. Uplink hands off at `frameAccumulator`: the driver's
   read buffer is returned at once and a new frame buffer moves on. Without this, "who holds what" is the
   hardest thing to read off the topology.
2. **Off-path inputs** ②. Connections into this stage that are *not* on the path, as chips (`+ framer.dataOut`).
   They matter because they share the stage's queue. Hovering lists them; clicking one pivots the path to it.
3. **Stage cards and links.** A card shows the instance, its component and kind, and only the sizing facts for
   its role on this path: *allocates N B*, *holds N*, *queue D × S B* with the same need-vs-current `ubar` as the
   Queues tab, and finding flags. It has the same border colors as the topology (error/warning). A link shows the
   port pair, sync/guarded/async, and an **on-full badge** (`assert` in red, `drop`/`hook`) on async links.
   That badge is the most important single fact on a queue path.
4. **Off-path outputs and branches.** ⑂ marks a fork where the buffer or message can go elsewhere
   (`fprimeRouter.commandOut → cmdDisp`). Clicking it switches to that branch's path.
5. **Return legs** ③. Dashed, right to left, under the lane. They show how the buffer gets back to the pool
   without a second diagram.

**Below the lane.** The findings on this path, each tagged with the stage numbers it concerns (a click
scrolls the lane to the stage and pulses it). Beside them, **the path as a table**: stage, input port, storage,
holds, on-full. The table also serves as the accessible view, and it prints well.

Long paths scroll horizontally. Under ~900 px the lane switches to a vertical layout (cards stacked, arrows
pointing down) using the same markup.

## Entry points

Paths should be one click away from wherever the question comes up:

- **Topology side panel**: a "Paths through this instance (n)" section listing paths, plus *Trace from here*.
- **Buffer pools tab**: each client row gets a "path" link (the row already shows the in-flight breakdown).
- **Queues and ComQueue tabs**: a row opens the paths that end at, or pass through, that queue.
- **Findings**: B003, B001, Q005, Q006, C001 and C005 get a "Show path" link next to the hint button.
  `jumpTo` sends them to the Paths tab with that path selected.

## Data model

Extract paths in Python, beside the rules, and ship them in the JSON as `paths`. The JS only lays them out.

Indices below are the real ones from `examples/ref-undersized-report.html`.

```jsonc
"paths": [{
  "id": "buf/ComCcsds.commsBufferManager/ComCcsds.frameAccumulator/FileHandling.fileUplink",
  "kind": "buffer",                  // buffer | downlink | uplink | message | rategroup
  "group": "Uplink",                 // catalogue heading
  "title": "Link → FileUplink",
  "subject": "ComCcsds.commsBufferManager",   // pool or ComQueue the path is about
  "stages": [
    {"instance": "Ref.comDriver", "via": null, "role": "allocate", "holds": 1, "request": 1024, "owner": "A"},
    {"instance": "ComCcsds.comStub", "via": 88, "role": "forward", "holds": 0, "owner": "A"},
    {"instance": "ComCcsds.frameAccumulator", "via": 13, "role": "allocate", "holds": 1, "request": 1024, "owner": "B"},
    // ...
    {"instance": "FileHandling.fileUplink", "via": 10, "role": "queue", "holds": 10, "owner": "B"}
  ],                                  // "via" = index into "connections"
  "returns": [{"from": 6, "via": [11, 338, 332, 336, 335], "to": "ComCcsds.commsBufferManager"}],
  "branches": [{"at": 5, "path": "buf/…/CdhCore.cmdDisp"}],
  "budget": {"held": 11, "fits": 0, "pool": 28},
  "findings": [0, 1, 8]               // indices into "findings"
}]
```

The JS computes off-path inputs and outputs from `connections` (non-pattern by default, same toggle as the
topology). Referencing connections and findings by index keeps the payload small. Ref has about 10 paths. A
large deployment might have a few hundred, a few KB each, which is negligible next to `connections`.

### Changes to `analysis.py`

- `buffer_path` yields a BFS **tree** (a connection and node in visit order), not a linear path. Record the
  parent of each visited node so every leaf gives one root-to-leaf path. Paths that are prefixes of another are
  dropped. At each fork, the longest branch (or the one ending at a queue) becomes the main path and the others
  become `branches`.
- `buffers_held` returns structured `(stage, holds, basis)` tuples instead of the
  `"fileUplink queue 10"` strings. The B003 message and the `held` column are then rendered from those tuples, so
  the finding, the Buffer pools table and the path can't disagree.
- Q005, B003, B001 and Q006 record the path ids they were derived from (a `paths` list on `Finding`, also
  useful in JSON for CI tooling). This is how "Findings on this path" and "Show path" are exact rather than guessed.
- New module `paths.py` builds the catalogue from those walks plus the ComQueue and rate group tables, and adds
  return legs.

### Return legs

Find them by walking back from the last forward stage. Use `buffer_forwards` where the C++ was read (it
already maps `dataReturnIn → dataReturnOut/bufferDeallocate`). Otherwise use the `*Return*`/`deallocate` port
naming convention, and stop at the pool. If no return to the pool is found, that is worth saying: show a
dashed "no return to pool found" stub (a possible leak or an unmodelled component) rather than nothing.

### Trace your own

Do this in JS over `connections` + `instances[].settings.buffer_forwards`, with the same depth limit (6) and
BufferManager stop rule as `buffer_path`. Label it as a plain wiring trace, not the analysis model: no budget
strip and no ownership tracks. That keeps one source of truth for anything that produces a number.

## Phasing

1. **MVP.** `paths.py` with buffer loops and ComQueue downlink paths. Paths tab with the catalogue, lane
   (stages, links, on-full badges, off-path chips, branches), findings list and table. Entry points from Buffer
   pools rows, the Topology side panel, and findings. Deep link `#paths/<id>`.
2. **Return legs, ownership tracks, budget strip.** Uplink paths from `_receive_chain`. "Show in topology" highlight.
3. **Trace your own** (JS), message chains, rate groups, baseline diff marks on stages (new or worse finding
   since `--baseline`), and the vertical layout for narrow screens.

## Testing

- Unit: `paths.py` against the `mini` fixture (hand-checked stage lists) and Ref (`test_fprime_ref.py`). Assert
  the uplink path to fileUplink has the 7 stages above, its budget is `held=11, fits=0`, and it carries Q005.
- Consistency: for every B003 and Q005 finding, the held total equals the sum of `holds` on its path.
- Report: extend `scripts/docs-screenshots.js` with a Paths tab shot, and check there are no console errors.

## Open questions

1. **Its own tab, or a mode of the Topology tab?** The proposal is a tab: the lane needs the full width, and a
   tab gets a deep link and a place in the docs. The cost is one more tab (there are already nine).
2. **Do sync-only chains belong?** Rate groups and command dispatch are mostly sync calls with no storage. Leaving
   them out keeps the catalogue about sizing. Including them helps with "who runs on which thread".
3. **Which paths matter most to you?** That decides the default selection and grouping (for example, putting
   uplink first for a radio-heavy deployment).
