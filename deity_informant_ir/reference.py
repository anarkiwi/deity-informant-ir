"""The invariants of one instruction and the reference execution of its operations.

A consumer checks each instruction a provider returns with ``check`` and runs it with ``step``.
``run`` is a whole reference machine over flat memory and a scripted port bus.
"""

from collections import defaultdict
from dataclasses import dataclass, field
import operator

from . import Access, Address, Instruction, Site
from .provider import Truncated

__all__ = ["Block", "Result", "check", "decode", "run", "step", "window"]

_BINARY = {
    "INT_ADD": operator.add,
    "INT_SUB": operator.sub,
    "INT_AND": operator.and_,
    "INT_OR": operator.or_,
    "INT_XOR": operator.xor,
    "INT_MULT": operator.mul,
    "INT_EQUAL": operator.eq,
    "INT_NOTEQUAL": operator.ne,
    "INT_LESS": operator.lt,
    "INT_LESSEQUAL": operator.le,
}
_DIRECT = {"BRANCH", "CALL", "CBRANCH"}
_INDIRECT = {"RETURN", "BRANCHIND", "CALLIND"}
_CALLS = {"CALL", "CALLIND"}
_CONDITIONAL = {"CBRANCH", "REPEAT"}
_ADDRESS_BYTES = {8: 1, 16: 2, 24: 4, 32: 4, 64: 8}


@dataclass(frozen=True, slots=True)
class Result:
    """The state a run leaves, its ordered port accesses and the instructions it completed."""

    pc: int
    registers: bytes
    memory: bytes = field(repr=False)
    ports: tuple[tuple[str, int, int], ...]
    steps: int


@dataclass(frozen=True, slots=True)
class Block:
    """A checked instruction: its fetched bytes, the address after its spans, the access of
    each bus operation and the bytes its temporaries take."""

    instruction: Instruction
    code: bytes
    fall: int
    accesses: dict[int, Access]
    scratch: int
    stride: int
    inline: bool = False

    @property
    def pc(self):
        return self.instruction.site.pc.offset

    def offset(self, value):
        return value.offset * self.stride if value.space == "u" else value.offset

    def transfers(self):
        """Each way out as its kind and address, with ``None`` for a computed one. A
        conditional exit can precede the taken path's stack operations. The end of inline data
        is a continuation, as the end of a call is."""
        last = self.instruction.operations[-1].opcode
        for op in self.instruction.operations:
            if op.opcode in _DIRECT:
                yield op.opcode.lower(), op.aux
            elif op.opcode in _INDIRECT:
                yield op.opcode.lower(), None
            elif op.opcode == "REPEAT":
                yield "repeat", self.pc
            if op.opcode in _CALLS:
                yield "continuation", self.fall
        if last in _CONDITIONAL:
            yield "fall", self.fall
        elif self.inline and last not in _CALLS:
            yield "continuation", self.fall


def window(memory, pc, size, modulus):
    """Code bytes from ``pc``, which wrap at the end of the address space and not of the RAM."""
    return bytes(memory[pc : pc + size]) + bytes(memory[: max(pc + size - modulus, 0)])


def _bus(op, access, widest):
    direction = "read" if op.opcode == "LOAD" else "write"
    if access is None or access.direction != direction:
        raise ValueError("missing or inconsistent bus access")
    value = op.output if op.opcode == "LOAD" else op.inputs[1]
    if (
        access.width != 1
        or access.address != op.inputs[0]
        or (value is not None and value.width != 1)
        or access.address.width > (2 if access.role == "port" else widest)
    ):
        raise NotImplementedError("expected a byte bus operation")


def _values(op, register_bytes):
    for v in (*op.inputs, op.output):
        if v is None:
            continue
        if v.width not in (1, 2, 4, 8) or v.space not in ("c", "r", "u"):
            raise NotImplementedError(f"unsupported value {v}")
        if v.offset < 0 or (v.space == "c" and v.offset.bit_length() > 8 * v.width):
            raise ValueError("invalid value offset")
        if v.space == "r" and v.offset + v.width > register_bytes:
            raise ValueError("register outside supplied file")
    if op.output and op.output.space == "c":
        raise ValueError("assignment to constant")


def _extent(ins, modulus):
    """The bytes the spans cover and how many of them the instruction fetches."""
    pc = ins.site.pc.offset
    length = fetched = 0
    for span in ins.bytes:
        if span.start != Address("m", (pc + length) % modulus) or span.length < 1:
            raise ValueError("invalid instruction span")
        length += span.length
    accesses = {}
    for access in ins.accesses:
        if access.direction == "fetch":
            addr = access.address
            if access.width != 1 or addr.space != "c" or addr.offset != (pc + fetched) % modulus:
                raise ValueError("invalid instruction fetch")
            fetched += 1
        elif access.operation in accesses:
            raise ValueError("multiple accesses for a bus operation")
        else:
            accesses[access.operation] = access
    if not 0 < fetched <= length:
        raise ValueError("instruction fetch length mismatch")
    return length, fetched, accesses


def check(instruction: Instruction, data: bytes, provider) -> Block:
    """Require the invariants of an instruction that ``provider`` decoded from ``data``."""
    modulus, widest = 1 << provider.address_bits, _ADDRESS_BYTES[provider.address_bits]
    stride = 8 if provider.scalar_temporaries else 1
    length, fetched, accesses = _extent(instruction, modulus)
    if length > len(data):
        raise ValueError("invalid instruction length")
    ops, pc = instruction.operations, instruction.site.pc.offset
    scratch, defined, joins, reached = 0, set(), defaultdict(list), True
    for idx, op in enumerate(ops):
        for before in joins.pop(idx, ()):
            defined = defined & before if reached else set(before)
            reached = True
        if not reached:
            raise ValueError("operation after unconditional transfer")
        if op.opcode in _DIRECT and (op.aux is None or not 0 <= op.aux < modulus):
            raise ValueError("missing or invalid transfer destination")
        if op.opcode in _INDIRECT and op.inputs[0].width > widest:
            raise ValueError("indirect transfer exceeds address width")
        if op.opcode == "INT_CARRY" and op.inputs[0].width != op.inputs[1].width:
            raise ValueError("carry requires equal widths")
        if op.opcode == "CALLOTHER":
            raise NotImplementedError(f"external operation at {pc:#x}")
        if op.opcode in ("LOAD", "STORE"):
            _bus(op, accesses.get(idx), widest)
        for v in op.inputs:
            start = v.offset * stride
            if v.space == "u" and not defined.issuperset(range(start, start + v.width)):
                raise ValueError("read before temporary definition")
        _values(op, provider.register_bytes)
        if op.opcode == "SKIP":
            joins[idx + 1 + op.aux].append(frozenset(defined))
        reached = op.opcode not in _DIRECT | _INDIRECT or op.opcode == "CBRANCH"
        dst = op.output
        if dst and dst.space == "u":
            start = dst.offset * stride
            scratch = max(scratch, start + dst.width)
            defined.update(range(start, start + dst.width))
    if not ops or ops[-1].opcode not in _DIRECT | _INDIRECT | _CONDITIONAL:
        raise ValueError("missing control transfer")
    if fetched < length and ops[-1].opcode not in _INDIRECT:
        raise ValueError("inline data needs a computed transfer")
    return Block(
        instruction,
        data[:fetched],
        (pc + length) % modulus,
        accesses,
        scratch,
        stride,
        fetched < length,
    )


def decode(provider, memory, pc: int, *, variant: int = 0, mapping: str = "flat") -> Block:
    """The checked instruction at ``pc``. The bytes offered double, from ``fetch_bytes`` up to
    the whole memory, while the provider finds them truncated."""
    site = Site(Address("m", pc), mapping, variant)
    modulus, size = 1 << provider.address_bits, provider.fetch_bytes
    while True:
        data = window(memory, pc, size, modulus)
        try:
            instruction = provider.effects(site, data)
            break
        except Truncated:
            if size >= len(memory):
                raise
            size = min(2 * size, len(memory))
    if instruction.site != site:
        raise ValueError("provider changed instruction site")
    return check(instruction, data, provider)


def step(block: Block, registers: bytearray, bus, modulus: int) -> tuple[int, bool]:
    """Run the operations of one step on ``registers``. ``bus(access, address)`` reads a byte
    and ``bus(access, address, value)`` writes one. The result is the next PC and whether the
    instruction is complete, which it is not where a REPEAT suspends it."""
    spaces = {"r": registers, "u": bytearray(block.scratch)}

    def read(v):
        if v.space == "c":
            return v.offset
        start = block.offset(v)
        return int.from_bytes(spaces[v.space][start : start + v.width], "little")

    resume = 0
    for idx, op in enumerate(block.instruction.operations):
        if idx < resume:
            continue
        kind, dst = op.opcode, op.output
        args = tuple(map(read, op.inputs))
        if kind in ("CALL", "BRANCH"):
            return op.aux, True
        if kind in _INDIRECT:
            return args[0] % modulus, True
        if kind in _CONDITIONAL:
            if args[0]:
                return (op.aux, True) if kind == "CBRANCH" else (block.pc, False)
            continue
        if kind == "SKIP":
            resume = idx + 1 + op.aux if args[0] else 0
            continue
        if kind == "STORE":
            bus(block.accesses[idx], *args)
            continue
        if kind == "LOAD":
            if len(args) > 1 and not args[1]:
                continue
            result = bus(block.accesses[idx], args[0])
            if dst is None:
                continue
        elif kind in ("COPY", "INT_ZEXT"):
            result = args[0]
        elif kind == "INT_CARRY":
            result = sum(args) >> (8 * op.inputs[0].width)
        elif kind in ("INT_LEFT", "INT_RIGHT"):
            shift = operator.lshift if kind == "INT_LEFT" else operator.rshift
            result = shift(*args) if args[1] < 8 * op.inputs[0].width else 0
        else:
            result = _BINARY[kind](*args)
        start = block.offset(dst)
        value = result % (1 << (8 * dst.width))
        spaces[dst.space][start : start + dst.width] = value.to_bytes(dst.width, "little")
    return block.fall, True


def run(  # pylint: disable=too-many-arguments
    provider, memory, registers, entry: int, stop: int, *, limit: int, inputs=b""
) -> Result:
    """Execute from ``entry`` until the PC is ``stop``, for at most ``limit`` steps.

    ``memory`` is the RAM from address zero. Accesses with role ``port`` and data accesses past
    the RAM go to the port bus, whose reads take ``inputs`` in order. A callable ``inputs`` is
    a host: each read calls it with the address and the port accesses so far for its answer, or
    ``None`` when it has none. An instruction is decoded again where its fetched bytes have
    changed.
    """
    if len(registers) != provider.register_bytes:
        raise ValueError("wrong register size")
    modulus = 1 << provider.address_bits
    ram, reg, ports, blocks = bytearray(memory), bytearray(registers), [], {}
    answers = iter(()) if callable(inputs) else iter(inputs)

    def bus(access, address, value=None):
        if access.role != "port":
            address %= modulus
        if access.role != "port" and address < len(ram):
            if value is None:
                return ram[address]
            ram[address] = value
            return value
        kind = "in" if value is None else "out"
        if value is None:
            value = inputs(address, ports) if callable(inputs) else next(answers, None)
        if value is None:
            raise ValueError("missing port input")
        ports.append((kind, address, value))
        return value

    pc, steps = entry, 0
    for _ in range(limit):
        if pc == stop:
            break
        block = blocks.get(pc)
        if block is None or window(ram, pc, len(block.code), modulus) != block.code:
            if pc >= len(ram):
                raise ValueError(f"execution outside the RAM at {pc:#x}")
            block = blocks[pc] = decode(provider, ram, pc)
        pc, complete = step(block, reg, bus, modulus)
        steps += complete
    if pc != stop:
        raise TimeoutError(f"instruction limit at {pc:#x}")
    if next(answers, None) is not None:
        raise ValueError("unused port inputs")
    return Result(pc, bytes(reg), bytes(ram), tuple(ports), steps)
