"""Fixed-address program IR with physical locations, code extents and disjoint data."""

import json
from typing import Annotated, Literal

import msgspec

from . import _Record, _Text, _object
from .structured import Data

_Address = Annotated[int, msgspec.Meta(ge=0)]
_Size = Annotated[int, msgspec.Meta(ge=1)]
_Attrs = dict[_Text, int | str | bool]


class Location(_Record):
    kind: Literal["const", "local", "global", "stack"]
    value: _Address
    width: _Size


class Branch(_Record):
    when: bool
    target: _Address | None
    result: int | None
    width: _Size


class Op(_Record):
    pc: _Address
    size: _Size
    kind: _Text
    inputs: tuple[Location, ...] = ()
    output: Location | None = None
    branch: Branch | None = None
    text: str | None = None
    callee: _Address | None = None
    successors: tuple[_Address, ...] = ()
    attrs: _Attrs = msgspec.field(default_factory=dict)


class Block(_Record):
    address: _Address
    ops: tuple[Op, ...]


class Function(_Record):
    address: _Address | None
    entry: _Address
    defaults: tuple[int, ...]
    basis: _Text
    blocks: tuple[Block, ...]


class Issue(_Record):
    kind: _Text
    address: _Address
    length: _Address
    detail: str = ""


class Program(_Record):
    version: _Size
    entry: _Address
    size: _Size
    functions: tuple[Function, ...]
    data: tuple[Data, ...]
    issues: tuple[Issue, ...] = ()
    attrs: _Attrs = msgspec.field(default_factory=dict)
    schema: Literal[1] = 1


def _code(function):
    if function.address is not None:
        if function.entry < function.address:
            raise ValueError("negative function header size")
        if function.entry > function.address:
            yield function.address, function.entry
    for block in function.blocks:
        if not block.ops:
            raise ValueError("empty block")
        pc = block.address
        for op in block.ops:
            if pc != op.pc:
                raise ValueError("noncontiguous block")
            if op.output and op.output.kind == "const":
                raise ValueError("constant output")
            if op.branch and (op.branch.target is None) == (op.branch.result is None):
                raise ValueError("branch needs exactly one target or return value")
            pc += op.size
        yield block.address, pc


def validate(program: Program) -> None:
    """Require a complete partition into data and code, allowing shared code blocks."""
    if program.entry >= program.size:
        raise ValueError("invalid program entry")
    ranges = [(a, b, False) for f in program.functions for a, b in _code(f)]
    ranges.extend((d.address, d.address + len(d.content), True) for d in program.data)
    end = 0
    last_data = False
    for start, stop, data in sorted(ranges):
        if start == stop or stop > program.size or start > end:
            raise ValueError(f"invalid extent or uncovered bytes at {end}")
        if start < end and (data or last_data):
            raise ValueError(f"data overlap at {start}")
        end = max(end, stop)
        last_data = data
    if end != program.size:
        raise ValueError(f"missing data at {end}")


def decode(data: bytes) -> Program:
    """Check the typed wire form and byte partition."""
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=_object)
    if not isinstance(obj, dict) or "schema" not in obj:
        raise ValueError("missing layout schema")
    if b"\\u" in data:
        json.dumps(obj, ensure_ascii=False).encode("utf-8")
    program = msgspec.convert(obj, type=Program)
    validate(program)
    return program


def encode(program: Program) -> bytes:
    """Return canonical JSON including explicitly typed locations."""
    if not isinstance(program, Program):
        raise ValueError("expected layout Program")
    wire = msgspec.json.encode(program, order="sorted")
    if decode(wire) != program:
        raise ValueError("invalid layout records")
    return wire
