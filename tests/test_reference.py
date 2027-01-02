"""The shared invariant checker, reference interpreter and conformance suite on a toy provider."""

import pytest

import deity_informant_ir as ir
from deity_informant_ir import reference
from deity_informant_ir.provider import Builder, Provider, const, part
from deity_informant_ir.testing import conform

O = ir.Opcode
A, X, PHASE = (ir.Value("r", i, 1, ()) for i in range(3))
P = ir.Value("r", 4, 2, ())
STOP = 0x80


class _Builder(Builder):
    address_bits = 16
    pointer_bytes = 2
    byte_order = "big"

    def flag(self, opcode, left, right):
        return self.op(opcode, left, const(right, left.width))


def _sum(b):
    """Add X to A and count X down, one step for each value of X."""
    with b.unless(b.flag(O.INT_EQUAL, X, 0)):
        b.op(O.INT_ADD, A, X, dst=A)
        b.adjust(X, -1)
    b.repeat(X)


def _choose(b):
    """A becomes 9 where X is 0 and else 5 more than A, then X becomes the old A or one more.
    X of 2 or more leaves for STOP from inside the skipped operations."""
    picked = b.temp()
    b.move(picked, const(9))
    known = b.op(O.INT_ADD, A, 0)
    with b.unless(b.flag(O.INT_EQUAL, X, 0)):
        b.move(picked, b.add(known, 5))
        b.adjust(A, 1)
        with b.unless(b.flag(O.INT_LESS, X, 2)):
            b.ops.append(ir.Op(O.BRANCH, (), aux=STOP))
    b.move(X, A)
    b.move(A, picked)


def _call(b):
    """Call the address in page zero that X holds."""
    return ir.Op(O.CALLIND, (b.zext(X), const(b.fall, 2)))


def _say(b):
    """Send the inline bytes up to a zero to port 1, one in each step, and go on after them."""
    while b.peek(b.inline):
        b.inline += 1
    b.inline += 1
    with b.unless(PHASE):
        b.move(P, const(b.site.pc.offset + 1, 2))
        b.move(PHASE, const(1))
    char = b.load(P)
    b.adjust(P, 1)
    with b.unless(b.flag(O.INT_EQUAL, char, 0)):
        b.bus("write", const(1, 2), char, "port", base=ir.Address("io", 1))
    b.repeat(char)
    b.move(PHASE, const(0))
    return ir.Op(O.BRANCHIND, (P,))


def _word(b):
    """Store P big-endian at the address that follows, and read it back into A and X."""
    high, low = b.fetch(), b.fetch()
    address = const(high.offset << 8 | low.offset, 2, low.origins + high.origins)
    b.store(address, P)
    value = b.load(address, width=2)
    b.move(A, part(value, 1))
    b.move(X, part(value, 0))


def _patch(b):
    """Store X over this instruction and run what is there then."""
    b.store(const(b.site.pc.offset, 2), X)
    b.repeat(const(1))


class Toy(Provider):
    name = "toy"
    register_bytes = 6
    fetch_bytes = 2
    address_bits = 16
    codes = {0: lambda b: None, 1: _sum, 2: _choose, 3: _call, 4: _say, 5: _word, 6: _patch}

    @staticmethod
    def effects(site, data):
        b = _Builder(site, data)
        return b.finish(Toy.codes[b.fetch("opcode").offset](b))


def _run(code, registers, *, at=0x100, stop=None, limit=99, **options):
    image = bytearray(1 << 16)
    image[at : at + len(code)] = code
    registers = bytes(registers).ljust(Toy.register_bytes, b"\0")
    stop = at + len(code) if stop is None else stop
    return reference.run(Toy, bytes(image), registers, at, stop, limit=limit, **options)


def test_repeat_counts_one_instruction():
    result = _run(b"\x01", [1, 4])
    assert result.registers[:2] == bytes([11, 0]) and result.steps == 1
    with pytest.raises(TimeoutError):
        _run(b"\x01", [1, 4], limit=3)
    assert _run(b"\x01\x00", [7, 0]).steps == 2


@pytest.mark.parametrize("x,expected", [(0, (9, 3)), (1, (8, 4)), (2, (4, 2))])
def test_skip_merges_temporaries_and_registers(x, expected):
    result = _run(b"\x02", [3, x], stop=STOP if x == 2 else None)
    assert tuple(result.registers[:2]) == expected and result.steps == 1


def test_computed_call_and_transfers():
    assert _run(b"\x03", [0, 0x40], stop=0x40).pc == 0x40
    block = reference.decode(Toy, b"\x03" + bytes(9), 0)
    assert list(block.transfers()) == [("callind", None), ("continuation", 1)]
    block = reference.decode(Toy, b"\x01" + bytes(9), 0)
    assert list(block.transfers()) == [("repeat", 0), ("branch", 1)]


def test_inline_data_is_read_and_not_fetched():
    text = b"inline text longer than the first fetch\0"
    result = _run(b"\x04" + text, [])
    assert bytes(v for _, _, v in result.ports) == text[:-1] and result.steps == 1
    block = reference.decode(Toy, b"\x04hi\0" + bytes(9), 0)
    assert block.code == b"\x04" and block.fall == 4 and block.inline
    assert list(block.transfers())[-2:] == [("branchind", None), ("continuation", 4)]
    with pytest.raises(ir.provider.Truncated):
        reference.decode(Toy, b"\x04" * 64, 0)


def test_big_endian_words_and_ports_past_the_ram():
    result = _run(b"\x05\x02\x00", [0, 0, 0, 0, 0x34, 0x12])
    assert result.memory[0x200:0x202] == b"\x12\x34" and result.registers[:2] == b"\x12\x34"
    registers = bytes([0, 0, 0, 0, 0x34, 0x12])
    memory = b"\x05\x02\x00" + bytes(13)
    result = reference.run(Toy, memory, registers, 0, 3, limit=9, inputs=b"\xaa\xbb")
    assert result.ports == (
        ("out", 0x200, 0x12),
        ("out", 0x201, 0x34),
        ("in", 0x200, 0xAA),
        ("in", 0x201, 0xBB),
    )
    host = reference.run(
        Toy,
        memory,
        registers,
        0,
        3,
        limit=9,
        inputs=lambda address, ports: address - 0x200 + len(ports),
    )
    assert host.registers[:2] == bytes([2, 4])
    for inputs, error in ((b"\xaa", "missing"), (b"\xaa\xbb\xcc", "unused")):
        with pytest.raises(ValueError, match=error):
            reference.run(Toy, memory, registers, 0, 3, limit=9, inputs=inputs)
    with pytest.raises(ValueError, match="outside the RAM"):
        reference.run(Toy, memory, registers, 0, 99, limit=99, inputs=b"\xaa\xbb")
    with pytest.raises(ValueError, match="register size"):
        reference.run(Toy, memory, b"", 0, 3, limit=9)


def test_changed_code_is_decoded_again():
    result = _run(b"\x06", [0, 0])
    assert result.memory[0x100] == 0 and result.steps == 1
    with pytest.raises(TimeoutError):
        _run(b"\x06", [0, 6])


def _fixed(ops, length=1, **facts):
    class Fixed(Provider):
        name = "fixed"
        register_bytes = 1
        fetch_bytes = 2
        address_bits = 16
        scalar_temporaries = facts.get("scalar", False)

        @staticmethod
        def effects(site, data):
            at = const(site.pc.offset, 2)
            fetch = ir.Access(0, 0, "fetch", "opcode", 1, at)
            spans = (ir.Span(site.pc, length),) if length else ()
            return ir.Instruction(site, spans, ops, (fetch,))

    return Fixed


U = ir.Value("u", 0, 1, ())
END = ir.Op(O.BRANCH, (), aux=0)
READ = ir.Access(0, 1, "read", "data", 1, const(5, 2))


@pytest.mark.parametrize(
    "ops,length,error",
    [
        ((END,), 2, "inline"),
        ((END,), 0, "fetch length"),
        ((END, END), 1, "after unconditional"),
        (
            (ir.Op(O.SKIP, (A,), aux=1), ir.Op(O.COPY, (A,), U), ir.Op(O.RETURN, (U,))),
            1,
            "temporary",
        ),
        ((ir.Op(O.COPY, (A,), U),), 1, "control transfer"),
        ((ir.Op(O.BRANCH, ()),), 1, "destination"),
        ((ir.Op(O.RETURN, (ir.Value("r", 0, 8, ()),)),), 1, "address width"),
        ((ir.Op(O.RETURN, (ir.Value("r", 1, 1, ()),)),), 1, "register"),
        ((ir.Op(O.COPY, (A,), const(1)), END), 1, "constant"),
        ((ir.Op(O.INT_CARRY, (A, const(1, 2)), A), END), 1, "carry"),
        ((ir.Op(O.LOAD, (const(5, 2),), A), END), 1, "bus access"),
    ],
)
def test_check_rejects(ops, length, error):
    with pytest.raises(ValueError, match=error):
        reference.decode(_fixed(ops, length), bytes(16), 0)


def test_check_refuses_what_no_consumer_runs():
    for ops in (
        (ir.Op(O.CALLOTHER, (A, A)), END),
        (ir.Op(O.COPY, (ir.Value("x", 0, 1, ()),), A), END),
    ):
        with pytest.raises(NotImplementedError):
            reference.decode(_fixed(ops), bytes(16), 0)
    wide = ir.Op(O.LOAD, (const(5, 2),), ir.Value("r", 0, 2, ()))
    kind = _fixed((wide, END))
    kind.register_bytes = 2
    site = ir.Site(ir.Address("m", 0), "flat", 0)
    ins = kind.effects(site, bytes(2))
    ins = ir.Instruction(ins.site, ins.bytes, ins.operations, (*ins.accesses, READ))
    with pytest.raises(NotImplementedError, match="byte bus"):
        reference.check(ins, bytes(2), kind)


def test_scalar_temporaries_are_slots():
    wide, next_ = ir.Value("u", 0, 2, ()), ir.Value("u", 1, 2, ())
    ops = (
        ir.Op(O.INT_ZEXT, (A,), wide),
        ir.Op(O.INT_ADD, (wide, const(0x1FF, 2)), next_),
        ir.Op(O.COPY, (wide,), A),
        ir.Op(O.RETURN, (next_,)),
    )
    block = reference.decode(_fixed(ops, scalar=True), bytes(16), 0)
    registers = bytearray([7])
    assert reference.step(block, registers, None, 1 << 16) == (0x206, True)
    assert registers == b"\x07" and block.scratch == 10


def test_conformance_suite():
    encodings = [b"\x00", b"\x01", b"\x02", (0x1234, b"\x03"), b"\x04hi\0", b"\x05\x02\x00"]
    seen = conform(Toy, encodings)
    assert {"SKIP", "REPEAT", "CALLIND", "BRANCHIND", "LOAD", "STORE"} <= seen.keys()
    assert conform(Toy(), [b"\x00"]) == {"BRANCH": 1}


def _broken(**changes):
    """Toy with one contract breach."""

    class Broken(Provider):
        name = "broken"
        register_bytes = 6
        fetch_bytes = 2
        address_bits = 16
        calls = []

        @staticmethod
        def effects(site, data):
            Broken.calls.append(data)
            if changes.get("greedy") and len(data) > 1:
                return Toy.effects(site, b"\x05" + data[1:].ljust(2, b"\0"))
            if changes.get("lenient") and len(data) < 3:
                data = data.ljust(3, b"\0")
            ins = Toy.effects(site, data)
            if changes.get("moved"):
                ins = ir.Instruction(_fixed(()).effects(site, data).site, *_fields(ins))
                return ir.Instruction(ir.Site(site.pc, "other", 0), *_fields(ins))
            if changes.get("unstable") and len(Broken.calls) % 2:
                return Toy.effects(site, b"\x00")
            return ins

    return Broken


def _fields(ins):
    return ins.bytes, ins.operations, ins.accesses


@pytest.mark.parametrize(
    "change,data,error",
    [
        ("moved", b"\x00", "function of site"),
        ("unstable", b"\x01", "function of site"),
        ("greedy", b"\x00", "bytes after"),
        ("lenient", b"\x05\x02\x00", "not truncated"),
    ],
)
def test_conformance_finds_breaches(change, data, error):
    with pytest.raises(AssertionError, match=error):
        conform(_broken(**{change: True}), [data])


def test_conformance_needs_a_provider_and_encodings():
    with pytest.raises(AssertionError, match="no encodings"):
        conform(Toy, [])
    with pytest.raises(AssertionError, match="Provider"):
        conform(type("Duck", (), {"effects": Toy.effects}), [b"\x00"])
    with pytest.raises(AssertionError, match="exactly one"):
        conform(Toy, [b"\x00\x00"])
