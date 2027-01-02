"""Local liveness, branch argument assignments, and copy cycles."""

import pytest

from deity_informant_ir.allocation import parallel_moves, plan
from deity_informant_ir.structured import Block, Edge, Function, Op, Program, validate


def _loop():
    first = Block(
        "first",
        ("a", "b"),
        (
            Op("constant", outputs=("k",), attrs={"value": 2}),
            Op("add", ("a", "k"), ("start",)),
            Op("jump", edges=(Edge("loop", ("start", "b")),)),
        ),
    )
    loop = Block(
        "loop",
        ("i", "unused"),
        (
            Op("add", ("i", "k"), ("next",)),
            Op("branch", ("i",), edges=(Edge("step"), Edge("done", ("i",)))),
        ),
    )
    step = Block(
        "step",
        (),
        (Op("copy", ("next",), ("copy",)), Op("jump", edges=(Edge("loop", ("copy", "k")),))),
    )
    done = Block(
        "done", ("out",), (Op("add", ("out", "b"), ("answer",)), Op("return", ("answer",)))
    )
    function = Function("root", (first, step, done, loop))
    validate(Program("root", (function,)))
    return function


def test_loop():
    slots = plan(_loop())
    assert "k" not in slots
    assert slots["a"] == slots["start"] == 0
    assert slots["b"] == 1
    assert len({slots[n] for n in ("b", "i", "unused")}) == 3
    assert len({slots[n] for n in ("b", "i", "next")}) == 3
    assert slots["b"] != slots["copy"]
    assert slots["b"] != slots["out"]
    assert max(slots.values()) == 2


def test_reservation():
    slots = plan(_loop(), reserved=5)
    assert slots.pop("a") == 0
    assert slots.pop("b") == 1
    assert min(slots.values()) == 5
    with pytest.raises(ValueError):
        plan(_loop(), reserved=-1)


def test_dead_outputs():
    block = Block("entry", (), (Op("pair", outputs=("dead", "value")), Op("return", ("value",))))
    slots = plan(Function("f", (block,)))
    assert slots["dead"] != slots["value"]


@pytest.mark.parametrize(
    "args",
    [
        ("a", "b", "c", "d", "e", "f"),
        ("b", "a", "d", "e", "c", "a"),
        ("b", "k", "a", "a", "d", "c"),
        ("b", "c", "d", "e", "f", "a"),
    ],
)
def test_parallel_transfer(args):
    names = tuple("abcdef")
    slots = {name: i for i, name in enumerate(names)}
    target = Block("join", names, (Op("halt"),))
    memory = list(names)
    scratch = None
    for dest, source in parallel_moves(Edge("join", args), target, slots):
        if source is None:
            assert scratch is not None
            value, scratch = scratch, None
        else:
            value = source if isinstance(source, str) else memory[source]
        if dest is None:
            assert scratch is None
            scratch = value
        else:
            memory[dest] = value
    assert scratch is None
    assert tuple(memory) == args


def test_misdirected():
    with pytest.raises(ValueError):
        parallel_moves(Edge("no"), Block("yes", (), ()), {})
