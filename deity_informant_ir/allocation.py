"""Local storage allocation and parallel copies for structured SSA programs."""

from collections import Counter, defaultdict, deque

from .structured import Block, Edge, Function


def _live(blocks, constants):
    """Propagate the last-use sets over predecessor edges until they stabilize."""
    last = {}
    parents = defaultdict(list)
    external = {}
    defined = {}
    for block in blocks:
        here = set(block.params)
        uses = {}
        for i, op in enumerate(block.ops):
            here.update(op.outputs)
            for value in op.inputs:
                uses[value] = i
            for edge in op.edges:
                parents[edge.target].append(block.name)
                for value in edge.args:
                    uses[value] = i
        defined[block.name] = here
        external[block.name] = uses.keys() - here - constants
        last[block.name] = uses
    work = deque(external)
    queued = set(work)
    while work:
        name = work.popleft()
        queued.remove(name)
        for parent in parents[name]:
            for value in external[name]:
                last[parent][value] = -1
            delta = external[name] - defined[parent] - external[parent]
            if delta:
                external[parent].update(delta)
                if parent not in queued:
                    work.append(parent)
                    queued.add(parent)
    return last, external


def _preorder(blocks):
    index = {block.name: block for block in blocks}
    seen = set()
    for root in blocks:
        pending = [root.name]
        while pending:
            name = pending.pop()
            if name not in seen:
                seen.add(name)
                block = index[name]
                yield block
                pending.extend(edge.target for edge in reversed(block.ops[-1].edges))


def _assign(names, live, slots, reserved, last):
    fresh = reserved
    for value in names:
        while fresh in live:
            fresh += 1
        slots[value] = fresh
        if value in last:
            live.add(fresh)
        fresh += 1


def plan(function: Function, reserved: int = 0) -> dict[str, int]:
    """Assign words to slots, excluding constants and preserving a fixed prefix."""
    if reserved < 0:
        raise ValueError("negative reserved slot count")
    blocks = function.blocks
    constants = {
        value
        for block in blocks
        for op in block.ops
        if op.kind == "constant"
        for value in op.outputs
    }
    last, external = _live(blocks, constants)
    slots = {}
    for block in _preorder(blocks):
        uses = last[block.name]
        live = {slots[v] for v in external[block.name]}
        _assign(block.params, live, slots, 0 if block is blocks[0] else reserved, uses)
        for pos, op in enumerate(block.ops):
            for value in op.inputs:
                if value not in constants and uses[value] == pos:
                    live.discard(slots[value])
            if op.kind != "constant":
                _assign(op.outputs, live, slots, reserved, uses)
    return slots


def parallel_moves(
    edge: Edge, target_block: Block, slots: dict[str, int]
) -> list[tuple[int | None, int | str | None]]:
    """Schedule edge assignments. None marks one scratch save or restore."""
    if edge.target != target_block.name:
        raise ValueError("unexpected target block")
    copies = {}
    for name, value in zip(target_block.params, edge.args, strict=True):
        dest = slots[name]
        source = slots.get(value, value)
        if source != dest:
            copies[dest] = source
    needed = Counter(copies.values())
    ready = deque(dest for dest in copies if not needed[dest])
    result = []
    while ready:
        dest = ready.popleft()
        source = copies.pop(dest)
        result.append((dest, source))
        needed[source] -= 1
        if not needed[source] and source in copies:
            ready.append(source)
    for first in tuple(copies):
        if first not in copies:
            continue
        result.append((None, first))
        dest = first
        while (source := copies.pop(dest)) != first:
            result.append((dest, source))
            dest = source
        result.append((dest, None))
    return result
