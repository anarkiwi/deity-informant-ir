"""Architecture-independent word SSA for structured program recovery and emission."""

import json
from typing import Annotated, Literal

import msgspec

from . import _object, _Record, _Text

_Address = Annotated[int, msgspec.Meta(ge=0)]


class Edge(_Record):
    target: _Text
    args: tuple[_Text, ...] = ()


class Op(_Record):
    kind: _Text
    inputs: tuple[_Text, ...] = ()
    outputs: tuple[_Text, ...] = ()
    attrs: dict[_Text, int | str | bool] = msgspec.field(default_factory=dict)
    edges: tuple[Edge, ...] = ()
    pc: _Address | None = None


class Block(_Record):
    name: _Text
    params: tuple[_Text, ...]
    ops: tuple[Op, ...]


class Function(_Record):
    name: _Text
    blocks: tuple[Block, ...]
    defaults: tuple[int, ...] = ()
    address: _Address | None = None


class Data(_Record):
    address: _Address
    content: bytes


class Program(_Record):
    entry: _Text
    functions: tuple[Function, ...]
    globals: tuple[int, ...] = ()
    data: tuple[Data, ...] = ()
    version: Literal[1] = 1
    attrs: dict[_Text, int | str | bool] = msgspec.field(default_factory=dict)


def decode(data: bytes) -> Program:
    """Validate a JSON program before returning typed records."""
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=_object)
    if not isinstance(obj, dict) or "version" not in obj:
        raise ValueError("missing program version")
    if b"\\u" in data:
        json.dumps(obj, ensure_ascii=False).encode("utf-8")
    program = msgspec.convert(obj, type=Program)
    validate(program)
    return program


def encode(program: Program) -> bytes:
    """Validate a constructed program and return deterministic JSON."""
    if not isinstance(program, Program):
        raise ValueError("expected Program")
    data = msgspec.json.encode(program, order="sorted")
    if decode(data) != program:
        raise ValueError("invalid structured records")
    return data


def validate(program: Program) -> None:
    """Check the graph and references across the typed records."""
    functions = {f.name: f for f in program.functions}
    if len(functions) != len(program.functions) or program.entry not in functions:
        raise ValueError("duplicate function or missing entry")
    for function in program.functions:
        if not function.blocks:
            raise ValueError("function has no entry block")
        if len(function.defaults) > len(function.blocks[0].params):
            raise ValueError(f"{function.name}: excess defaults")
        _check_body(function, functions)
    end = 0
    for region in sorted(program.data, key=lambda item: item.address):
        if not region.content or region.address < end:
            raise ValueError("overlapping or empty data region")
        end = region.address + len(region.content)


_TERMINATORS = {"jump": (1, 0), "branch": (2, 1), "return": (0, 1), "halt": (0, 2)}


def _check_body(function, functions):
    blocks = function.blocks
    index = {block.name: i for i, block in enumerate(blocks)}
    if len(index) != len(blocks):
        raise ValueError(f"{function.name}: duplicate block")
    predecessors = [[] for _ in blocks]
    definitions = {}
    for i, block in enumerate(blocks):
        if not block.ops or block.ops[-1].kind not in _TERMINATORS:
            raise ValueError(f"{block.name}: missing terminator")
        for param in block.params:
            _define(definitions, param, i, -1)
        for pos, op in enumerate(block.ops):
            if pos < len(block.ops) - 1 and (op.edges or op.kind in _TERMINATORS):
                raise ValueError(f"{block.name}: unexpected control transfer")
            if op.kind == "call" and op.attrs.get("callee") not in functions:
                raise ValueError(f"{block.name}: unknown callee")
            for name in op.outputs:
                _define(definitions, name, i, pos)
        term = block.ops[-1]
        count, maximum = _TERMINATORS[term.kind]
        if (
            term.outputs
            or len(term.edges) != count
            or len(term.inputs) > maximum
            or (term.kind == "branch" and not term.inputs)
        ):
            raise ValueError(f"{block.name}: invalid {term.kind} signature")
        for edge in term.edges:
            if edge.target not in index:
                raise ValueError(f"{block.name}: unknown target {edge.target}")
            target = index[edge.target]
            if len(edge.args) != len(blocks[target].params):
                raise ValueError(f"{block.name}: edge argument count mismatch")
            predecessors[target].append(i)
    dom = _dominators(predecessors)
    for i, block in enumerate(blocks):
        for pos, op in enumerate(block.ops):
            for name in (*op.inputs, *(arg for edge in op.edges for arg in edge.args)):
                if name not in definitions:
                    raise ValueError(f"{block.name}: undefined value {name}")
                owner, defined_at = definitions[name]
                if (owner == i and defined_at >= pos) or dom[i] & (1 << owner) == 0:
                    raise ValueError(f"{block.name}: definition of {name} does not dominate use")


def _define(definitions, name, owner, pos):
    if name in definitions:
        raise ValueError(f"duplicate SSA definition {name}")
    definitions[name] = (owner, pos)


def _dominators(predecessors):
    """Intersect predecessor dominator bitsets to a fixed point, starting at entry."""
    full = (1 << len(predecessors)) - 1
    dom = [full] * len(predecessors)
    dom[0] = 1
    changed = True
    while changed:
        changed = False
        for i in range(1, len(dom)):
            bits = full
            for parent in predecessors[i]:
                bits &= dom[parent]
            bits |= 1 << i
            if dom[i] != bits:
                dom[i] = bits
                changed = True
    return dom
