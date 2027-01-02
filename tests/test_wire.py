"""Cross-language acceptance, rejection and canonical representation."""

import json
import os
from pathlib import Path
import subprocess

import pytest

import deity_informant_ir as ir

FIXTURE = Path(__file__).with_name("fixture.json")
RUST = os.environ.get("DI_IR_ROUNDTRIP")
FLAG = {"space": "register", "offset": 9, "width": 1, "origins": []}
SKIP = {"opcode": "SKIP", "inputs": [FLAG], "output": None, "aux": 1}


def rust(data, valid):
    if RUST:
        result = subprocess.run([RUST], input=data, capture_output=True, check=False, timeout=10)
        if valid:
            assert result.returncode == 0, result.stderr
        else:
            assert result.returncode > 0 and not result.stdout
            assert result.returncode != 101, result.stderr
        return result.stdout
    return None


def accepted(record):
    data = json.dumps(record, indent=2).encode()
    canonical = json.dumps(
        record, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    assert ir.encode(ir.decode(data)) == canonical
    if RUST:
        assert rust(data, True) == canonical
        assert rust(ir.encode(ir.decode(data)), True) == canonical
        assert ir.encode(ir.decode(rust(data, True))) == canonical


def rejected(data):
    with pytest.raises(ValueError):
        ir.decode(data)
    rust(data, False)


@pytest.mark.parametrize(
    "domain",
    [
        {"kind": "unknown", "reason": "unreachable"},
        {"kind": "exact", "values": []},
        {"kind": "exact", "values": [0]},
        {"kind": "bounds", "low": 0, "high": 2**64 - 1},
        {"kind": "alternatives", "rows": [[0, 256], [1, 257]]},
        {"kind": "refused", "reason": "unsupported"},
    ],
)
def test_domains(domain):
    obj = json.loads(FIXTURE.read_bytes())
    obj["results"][0]["value"] = domain
    accepted(obj)


def test_variants_and_context():
    obj = json.loads(FIXTURE.read_bytes())
    obj["scope"]["horizon"] = {"kind": "closure", "proof": "0" * 64}
    graph = obj["graph"]
    inst = json.loads(FIXTURE.read_bytes())["graph"]["instructions"][0]
    inst["site"]["variant"] = 1
    graph["instructions"].append(inst)
    edge = graph["edges"][0]
    edge["context"] = [inst["site"]]
    edge["target"] = None
    edge["reason"] = "dynamic"
    obj["memory"] = None
    accepted(obj)


@pytest.mark.parametrize(
    ("path", "bad"),
    [
        ("version", 2),
        ("version", True),
        ("version", 1.0),
        ("scope.cpu", ""),
        ("scope.cpu", "\ud800"),
        ("scope.image", "F" * 64),
        ("scope.image", "0" * 63),
        ("scope.image", "0" * 64 + "\n"),
        ("scope.states.0.image", "g" * 64),
        ("scope.horizon", {"kind": "closure", "proof": "x" * 64}),
        ("graph.revision", "-" * 64),
        ("evidence.1.certificate", "G" * 64),
        ("scope.states.1.label", "first"),
        ("scope.horizon.calls", [2]),
        ("scope.entries.0.assumptions.0.values", [2, 1]),
        ("scope.sensitive.0.offset", -1),
        ("scope.sensitive.0.offset", 2**64),
        ("scope.volatile.0.length", 2**64 - 1),
        ("scope.volatile.0.length", 0),
        ("graph.instructions.0.site.variant", 1),
        ("graph.instructions.0.operations.0.opcode", "ADC"),
        ("graph.instructions.0.operations.0.inputs", []),
        ("graph.instructions.0.operations.0", SKIP | {"aux": 0}),
        ("graph.instructions.0.operations.0", SKIP | {"aux": None}),
        ("graph.instructions.0.operations.0", SKIP | {"aux": 1}),
        ("graph.instructions.0.operations.0", SKIP | {"inputs": []}),
        ("graph.instructions.0.operations.1", SKIP | {"opcode": "REPEAT", "output": FLAG}),
        ("graph.instructions.0.operations.1", SKIP | {"opcode": "CALLIND"}),
        ("graph.instructions.0.accesses.1.direction", "read"),
        ("graph.instructions.0.accesses.1.operation", 7),
        ("graph.instructions.0.accesses.0.width", 0),
        ("graph.edges.0.reason", "unresolved"),
        ("graph.edges.0.source.pc.offset", 0),
        ("evidence.0.events.0.state", "absent"),
        ("evidence.0.events.0.access.ordinal", 99),
        ("evidence.1.kind", "observation"),
        ("evidence.3.certificate", "0" * 64),
        ("memory.revision", "0" * 64),
        ("memory.states.0.label", "β"),
        ("memory.states.0.values.0.value", 256),
        ("correspondence.0.sources", []),
        ("correspondence.0.sources.0.site.mapping", "other"),
        ("results.0.value", {"kind": "exact", "values": [0, 0]}),
        ("results.0.value", {"kind": "bounds", "low": 1, "high": 0}),
        ("results.0.value", {"kind": "alternatives", "rows": [[1, 2], [3]]}),
        ("results.0.value", {"kind": "unknown", "reason": "absent", "values": []}),
    ],
)
def test_inconsistent_record(path, bad):
    obj = json.loads(FIXTURE.read_bytes())
    node = obj
    *parts, last = path.split(".")
    for part in parts:
        node = node[int(part) if part.isdigit() else part]
    node[int(last) if last.isdigit() else last] = bad
    rejected(json.dumps(obj).encode())


@pytest.mark.parametrize("field", [b'"version":1', b'"kind":"finite"', b'"width":2'])
def test_duplicate_key(field):
    data = FIXTURE.read_bytes()
    assert field in data
    rejected(data.replace(field, field + b"," + field, 1))


def test_operation_vocabulary():
    record = json.loads(FIXTURE.read_bytes())
    ops = record["graph"]["instructions"][0]["operations"]
    value = ops[0]["output"]
    binary = (
        "INT_ADD INT_SUB INT_AND INT_OR INT_XOR INT_LEFT INT_RIGHT INT_EQUAL "
        "INT_NOTEQUAL INT_LESS INT_LESSEQUAL INT_CARRY INT_MULT"
    )
    for names, arity, output in (
        ("COPY INT_ZEXT", 1, value),
        (binary, 2, value),
        ("LOAD", 2, None),
        ("CBRANCH BRANCHIND CALL RETURN REPEAT", 1, None),
        ("CALLIND", 2, None),
        ("BRANCH", 0, None),
        ("CALLOTHER", 2, value),
    ):
        for opcode in names.split():
            ops.append({"opcode": opcode, "inputs": [value] * arity, "output": output, "aux": 0})
    ops.insert(2, {"opcode": "SKIP", "inputs": [value], "output": None, "aux": len(ops) - 3})
    assert {op["opcode"] for op in ops} == set(ir.Opcode)
    accepted(record)


def test_skip_within_an_instruction():
    record = json.loads(FIXTURE.read_bytes())
    record["graph"]["instructions"][0]["operations"].insert(0, SKIP)
    accepted(record)


def test_omitted_nullable_fields():
    record = json.loads(FIXTURE.read_bytes())
    data = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    del record["graph"]["instructions"][0]["operations"][1]["output"]
    del record["graph"]["edges"][0]["reason"]
    del record["evidence"][0]["events"][0]["target"]
    raw = json.dumps(record).encode()
    assert ir.encode(ir.decode(raw)) == data
    if RUST:
        assert rust(raw, True) == data
