"""Exercise structured program wire format and graph validation."""

from msgspec.structs import replace
import pytest

from deity_informant_ir.structured import Block, Data, Edge, Function, Op, Program, decode, encode


def _program(*blocks):
    return Program("main", (Function("main", blocks),))


def _branch(targets):
    return Op("branch", ("%arg",), edges=tuple(Edge(name) for name in targets))


def test_codec():
    body = Block("^entry", ("%arg",), (_branch(["^entry2", "^end"]),))
    mid = Block("^entry2", (), (Op("jump", edges=(Edge("^end"),)),))
    end = Block("^end", (), (Op("return", ("%arg",)),))
    p = Program(
        "start", (Function("start", (body, end, mid), (-1,), 40),), (20,), (Data(4, b"\0\xff"),)
    )
    wire = encode(p)
    assert decode(wire) == p
    assert encode(decode(wire)) == wire
    assert b'"content":"AP8="' in wire
    for bad in (b'"version":1,"version":1', b'"version":2', b'"bogus":1'):
        with pytest.raises(ValueError):
            decode(wire.replace(b'"version":1', bad))


def test_headers():
    stop = Block("entry", (), (Op("halt"),))
    p = _program(stop)
    for bad in (
        None,
        replace(p, entry="absent"),
        replace(p, functions=p.functions * 2),
        replace(p, data=(Data(1, b"12"), Data(2, b"3"))),
        replace(p, functions=(Function("main", (stop,), (5,)),)),
        replace(p, functions=list(p.functions)),
        _program(),
        _program(stop, stop),
    ):
        with pytest.raises(ValueError):
            encode(bad)


@pytest.mark.parametrize(
    "ops",
    [
        (),
        (Op("call"), Op("return")),
        (Op("return"), Op("halt")),
        (Op("branch", edges=(Edge("b"), Edge("b"))),),
        (Op("jump", edges=(Edge("missing"),)),),
        (Op("jump", edges=(Edge("b", ("n",)),)),),
        (Op("jump", edges=(Edge("entry", ("missing",)),)),),
        (Op("constant", outputs=("n",)), Op("return")),
        (Op("copy", ("x",), ("x",)), Op("return")),
    ],
)
def test_invalid_operations(ops):
    with pytest.raises(ValueError):
        encode(_program(Block("entry", ("n",), ops), Block("b", (), (Op("halt"),))))


def test_dominance_across_backedges():
    first = Block("first", ("%arg",), (_branch(["left", "right"]),))
    left = Block("left", (), (Op("copy", ("%arg",), ("x",)), Op("jump", edges=(Edge("merge"),))))
    right = Block("right", (), (Op("jump", edges=(Edge("merge"),)),))
    merge = Block(
        "merge", (), (Op("call", ("x",), attrs={"callee": "main"}), _branch(["merge", "left"]))
    )
    with pytest.raises(ValueError, match="dominate"):
        encode(_program(first, merge, left, right))
    assert (
        decode(
            encode(_program(replace(first, ops=(_branch(["left", "left"]),)), merge, left))
        ).entry
        == "main"
    )


def test_wire_identity():
    p = _program(Block("entry", (), (Op("halt"),)))
    wire = encode(p)
    with pytest.raises(ValueError, match="missing program version"):
        decode(wire.replace(b',"version":1', b""))
    with pytest.raises(ValueError):
        decode(wire.replace(b'"main"', b'"\\ud800"'))
    assert decode(wire.replace(b'"main"', b'"\\u03b2"')).entry == "β"
