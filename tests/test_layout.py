"""Physical program layouts and malformed wire records."""

import json
import pytest
from deity_informant_ir import layout


def _program():
    reg = layout.Location("local", 0, 8)
    stack = layout.Location("stack", 0, 8)
    check = layout.Op(
        3, 2, "check", (reg,), stack, layout.Branch(False, None, 0, 8), successors=(5,)
    )
    ret = layout.Op(5, 1, "return", (stack,))
    blocks = (layout.Block(3, (check,)), layout.Block(5, (ret,)))
    function = layout.Function(2, 3, (0,), "root", blocks)
    return layout.Program(2, 3, 8, (function,), (layout.Data(0, b"ab"), layout.Data(6, b"cd")))


def test_wire():
    wire = layout.encode(_program())
    assert layout.decode(wire) == _program()
    obj = json.loads(wire)
    assert obj["schema"] == 1
    assert obj["functions"][0]["blocks"][0]["ops"][0]["branch"]["result"] == 0
    assert [item["address"] for item in obj["data"]] == [0, 6]
    with pytest.raises(ValueError, match="expected layout"):
        layout.encode(obj)
    with pytest.raises(ValueError, match="schema"):
        layout.decode(b"{}")


@pytest.mark.parametrize(
    "path,value,error",
    [
        (["entry"], 8, "invalid program entry"),
        (["size"], 9, "missing data"),
        (["data", 1, "address"], 5, "data overlap"),
        (["data", 1, "address"], 7, "invalid extent"),
        (["functions", 0, "address"], 4, "negative function"),
        (["functions", 0, "blocks", 0, "ops"], [], "empty block"),
        (["functions", 0, "blocks", 0, "address"], 4, "noncontiguous"),
        (["functions", 0, "blocks", 0, "ops", 0, "output", "kind"], "const", "constant output"),
        (["functions", 0, "blocks", 0, "ops", 0, "branch", "target"], 5, "branch needs"),
    ],
)
def test_invalid_layout(path, value, error):
    obj = json.loads(layout.encode(_program()))
    target = obj
    for name in path[:-1]:
        target = target[name]
    target[path[-1]] = value
    with pytest.raises(ValueError, match=error):
        layout.decode(json.dumps(obj).encode())
