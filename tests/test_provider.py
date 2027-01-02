"""A toy big-endian provider over the shared base classes."""

import pytest

import deity_informant_ir as ir
from deity_informant_ir.provider import Builder, Provider, Truncated, const

O = ir.Opcode
A, X = (ir.Value("r", i, 1, ()) for i in range(2))
TOP = 0xFFFF


class _Builder(Builder):
    address_bits = 16
    pointer_bytes = 2


class Toy(Provider):
    """00 falls through, 01 nn adds to A, 02 hhll stores A, 03 compares X and 04 hhll jumps.
    05 counts X down to zero a step at a time, clearing A unless X is 1, and 06 jumps past the
    inline bytes that follow it up to a zero."""

    name = "toy"
    register_bytes = 2
    fetch_bytes = 3
    address_bits = 16

    @staticmethod
    def effects(site, data):
        b = _Builder(site, data)
        code = b.fetch("opcode").offset
        if code == 1:
            b.op(O.INT_ADD, A, b.fetch(), dst=A)
        elif code in (2, 4):
            high, low = b.fetch(), b.fetch()
            target = const(high.offset << 8 | low.offset, 2, low.origins + high.origins)
            if code == 4:
                return b.finish(ir.Op(O.BRANCH, (), aux=target.offset))
            b.bus("write", target, A)
        elif code == 3:
            high = b.shift(b.op(O.INT_ZEXT, A, dst=b.temp(2)), 8)
            wide = b.join(high, b.op(O.INT_ZEXT, X, dst=b.temp(2)))
            b.move(X, b.mask(b.op(O.INT_LESS, wide, 0x100), 1))
            b.bus("read", X, b.temp(), "port", base=ir.Address("io", 7), index=X)
        elif code == 5:
            with b.unless(X):
                pass
            with b.unless(b.op(O.INT_EQUAL, X, 1)):
                b.move(A, const(0))
            b.op(O.INT_SUB, X, 1, dst=X)
            b.repeat(X)
        elif code == 6:
            while b.peek(b.inline):
                b.inline += 1
            b.inline += 1
            return b.finish(ir.Op(O.BRANCHIND, (const(b.fall, 2),)))
        return b.finish()


def _site(pc):
    return ir.Site(ir.Address("m", pc), "flat", 0)


def test_protocol_and_facts():
    provider: ir.InstructionEffects = Toy()
    assert ir.Provider is Provider and isinstance(provider, Provider)
    assert Toy.effects(_site(0), b"\0") == provider.effects(_site(0), b"\0")
    assert (Toy.name, Toy.register_bytes, Toy.fetch_bytes, Toy.address_bits) == ("toy", 2, 3, 16)
    assert not Toy.scalar_temporaries


def test_fall_through_and_fetch():
    ins = Toy.effects(_site(0x10), b"\x01\x05\xff")
    assert ins.bytes == (ir.Span(ir.Address("m", 0x10), 2),)
    assert [(a.direction, a.role, a.ordinal, a.address.offset) for a in ins.accesses] == [
        ("fetch", "opcode", 0, 0x10),
        ("fetch", "operand", 1, 0x11),
    ]
    assert all(a.address.width == 2 and a.modulus == 1 << 16 for a in ins.accesses)
    add, branch = ins.operations
    assert add == ir.Op(O.INT_ADD, (A, const(5, 1, (ir.Address("m", 0x11),))), A)
    assert branch == ir.Op(O.BRANCH, (), aux=0x12)


def test_wrapped_store():
    ins = Toy.effects(_site(TOP), b"\x02\x12\x34")
    assert ins.bytes == (ir.Span(ir.Address("m", TOP), 1), ir.Span(ir.Address("m", 0), 2))
    store, branch = ins.operations
    target = const(0x1234, 2, (ir.Address("m", 1), ir.Address("m", 0)))
    assert store == ir.Op(O.STORE, (target, A)) and branch.aux == 2
    write = ins.accesses[-1]
    assert (write.operation, write.ordinal, write.direction, write.role) == (0, 3, "write", "data")
    assert write.base == ir.Address("m", 0x1234) and write.index is None


def test_transfer_replaces_fall_through():
    ins = Toy.effects(_site(0), b"\x04\x80\x00")
    assert ins.operations == (ir.Op(O.BRANCH, (), aux=0x8000),)


def test_widths_and_port():
    ins = Toy.effects(_site(0), b"\x03")
    zext, left, _, joined, less, mask, move, load, _ = ins.operations
    assert (zext.output, left.output) == (ir.Value("u", 0, 2, ()), ir.Value("u", 2, 2, ()))
    assert joined.opcode is O.INT_OR and less.inputs[0] == joined.output
    assert left.inputs[1] == const(8) and left.opcode is O.INT_LEFT
    assert less.inputs[1] == const(0x100, 2) and less.output.width == 1
    assert mask.inputs == (less.output, const(1)) and move == ir.Op(O.COPY, (mask.output,), X)
    assert load == ir.Op(O.LOAD, (X,), ir.Value("u", 10, 1, ()))
    port = ins.accesses[-1]
    assert (port.operation, port.ordinal, port.role) == (7, 0, "port")
    assert (port.base, port.index) == (ir.Address("io", 7), X)


def test_right_shift():
    b = _Builder(_site(0), b"")
    assert b.shift(A, -3) == ir.Value("u", 0, 1, ()) and b.ops[0].opcode is O.INT_RIGHT
    assert b.shift(A, 0) is A


def test_truncated():
    with pytest.raises(Truncated, match="truncated"):
        Toy.effects(_site(0), b"\x02\x12")
    assert issubclass(Truncated, ValueError)


def test_skip_and_repeat():
    equal, skip, move, sub, repeat, branch = Toy.effects(_site(0), b"\x05").operations
    assert skip == ir.Op(O.SKIP, (equal.output,), aux=1) and move.output == A
    assert sub.output == X and repeat == ir.Op(O.REPEAT, (X,)) and branch.aux == 1


def test_inline_data_is_spanned_and_not_fetched():
    with pytest.raises(Truncated):
        Toy.effects(_site(TOP - 1), b"\x06ab")
    ins = Toy.effects(_site(TOP - 1), b"\x06ab\0\x01")
    assert ins.bytes == (ir.Span(ir.Address("m", TOP - 1), 2), ir.Span(ir.Address("m", 0), 2))
    assert [a.direction for a in ins.accesses] == ["fetch"]
    assert ins.operations == (ir.Op(O.BRANCHIND, (const(2, 2),)),)
    b = _Builder(_site(0), b"\x06a")
    b.inline = 1
    with pytest.raises(ValueError, match="inline"):
        b.fetch()


def test_skip_needs_a_later_operation():
    flag = ir.Op(O.SKIP, (X,), aux=1)
    end = ir.Op(O.BRANCH, (), aux=0)
    ir.Instruction(_site(0), (), (flag, end, end), ())
    for ops in ((flag, end), (ir.Op(O.SKIP, (X,)), end, end), (ir.Op(O.SKIP, (X,), aux=0), end)):
        with pytest.raises(ValueError, match="skip"):
            ir.Instruction(_site(0), (), ops, ())
    for bad in ((O.SKIP, (X, X)), (O.REPEAT, ()), (O.CALLIND, (X,))):
        with pytest.raises(ValueError, match="input count"):
            ir.Op(*bad)
    assert ir.Op(O.CALLIND, (X, X)).output is None


def test_effects_required():
    class Silent(Provider):  # pylint: disable=abstract-method
        name = "silent"
        register_bytes = 1
        fetch_bytes = 1
        address_bits = 8

    with pytest.raises(TypeError, match="abstract"):
        Silent()  # pylint: disable=abstract-class-instantiated


@pytest.mark.parametrize(
    "facts",
    [
        {"name": ""},
        {"name": None},
        {"register_bytes": 0},
        {"register_bytes": None},
        {"fetch_bytes": True},
        {"fetch_bytes": 257, "address_bits": 8},
        {"address_bits": 12},
    ],
)
def test_provider_facts_enforced(facts):
    body = {"name": "cpu", "register_bytes": 1, "fetch_bytes": 1, "address_bits": 16} | facts
    with pytest.raises(TypeError, match="needs a|fetches more"):
        type("Cpu", (Provider,), {k: v for k, v in body.items() if v is not None})


@pytest.mark.parametrize(
    "facts", [{}, {"address_bits": 16}, {"address_bits": 24, "pointer_bytes": 2}]
)
def test_builder_facts_enforced(facts):
    with pytest.raises(TypeError, match="needs a valid|narrower"):
        type("Bad", (Builder,), facts)
