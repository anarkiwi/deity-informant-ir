"""Python record construction, scope equality and provider contracts."""

from pathlib import Path

from msgspec.structs import replace
import pytest

import deity_informant_ir as ir


@pytest.fixture(name="sample", scope="module")
def fixture_sample():
    return ir.decode(Path(__file__).with_name("fixture.json").read_bytes())


def test_immutable_records(sample):
    with pytest.raises(AttributeError):
        sample.scope.driver = "other"
    with pytest.raises(TypeError):
        sample.graph.instructions[0].accesses[1] = None
    assert sample.graph.instructions[0].operations[0].opcode is ir.Opcode.LOAD
    assert list(map(type, sample.evidence)) == [
        ir.Observation,
        ir.CertifiedFacts,
        ir.SyntheticResult,
        ir.PathFacts,
    ]
    assert sample.memory.writes[0] == sample.correspondence[0].sources[0]


def test_compatible(sample):
    sample.require_compatible(replace(sample, results=(), evidence=(), memory=None))
    with pytest.raises(ValueError, match="version"):
        sample.require_compatible(replace(sample, version=2))
    scope = sample.scope
    for other in (
        replace(scope, states=scope.states[::-1]),
        replace(scope, horizon=ir.Finite((3, 2))),
        replace(scope, mapping="other"),
        replace(scope, sensitive=()),
    ):
        with pytest.raises(ValueError, match="scope"):
            sample.require_compatible(replace(sample, scope=other))
    with pytest.raises(ValueError, match="graph"):
        sample.require_compatible(replace(sample, graph=replace(sample.graph, edges=())))


def test_providers(sample):
    (ins,) = sample.graph.instructions
    key = sample.results[0].access

    class Counter:
        def effects(self, site: ir.Site, data: bytes) -> ir.Instruction:
            if site != ins.site or data != b"\x01\x09":
                raise ValueError("unknown instruction")
            return ins

        def execute(self, scope, states):
            if not set(states).issubset(scope.states):
                raise ValueError("state outside scope")
            return tuple(ir.Event(s.label, ins.site, "tick", access=key) for s in states)

    provider: ir.InstructionEffects = Counter()
    runner: ir.BatchExecution = Counter()
    assert provider.effects(ins.site, b"\x01\x09").accesses[1].direction == "write"
    with pytest.raises(ValueError, match="unknown instruction"):
        provider.effects(ins.site, b"")
    events = runner.execute(sample.scope, sample.scope.states[::-1])
    observed = replace(sample, evidence=(ir.Observation(events),))
    back = ir.decode(ir.encode(observed))
    assert [event.state for event in back.evidence[0].events] == ["β", "first"]


def test_outputs_and_predicates(sample):
    load, store = sample.graph.instructions[0].operations
    with pytest.raises(ValueError, match="input"):
        replace(load, inputs=store.inputs)
    discarded = replace(load, inputs=store.inputs, output=None)
    assert discarded.output is None
    for op in (ir.Opcode.COPY, ir.Opcode.INT_ZEXT):
        with pytest.raises(ValueError, match="output"):
            ir.Op(op, load.inputs)
    with pytest.raises(ValueError, match="output"):
        replace(store, output=load.output)
    with pytest.raises(ValueError, match="input"):
        ir.Op(ir.Opcode.BRANCH, load.inputs)


def test_canonical_nulls_and_integer_limits(sample):
    span = ir.Span(ir.Address("mmio", 2**64 - 1), 1)
    snapshot = replace(sample, memory=None, scope=replace(sample.scope, volatile=(span,)))
    wire = ir.encode(snapshot)
    assert b'"memory":null' in wire
    assert ir.decode(wire.replace(b'"memory":null,', b"")) == snapshot
    assert ir.decode(wire.replace(b'"aux":null,', b"")) == snapshot
    with pytest.raises(ValueError):
        ir.Span(span.start, 2)
    with pytest.raises(ValueError):
        ir.encode(replace(snapshot, scope=replace(snapshot.scope, horizon=ir.Finite((2**64, 0)))))


def test_manual_records_checked(sample):
    with pytest.raises(ValueError):
        ir.encode(replace(sample, results=list(sample.results)))
    with pytest.raises(ValueError):
        ir.encode(replace(sample, scope=replace(sample.scope, driver=object())))
    with pytest.raises(ValueError):
        ir.encode(sample.scope)
    with pytest.raises(ValueError):
        ir.encode(replace(sample, scope=replace(sample.scope, entries=())))


def test_cross_record_references(sample):
    observation, certificate, synthetic, paths = sample.evidence
    (event,) = observation.events
    unknown = replace(event.site, variant=1)
    edge = sample.graph.edges[0]

    def check(record):
        ir.encode(replace(sample, evidence=(paths, certificate, record)))

    check(replace(synthetic, frontier=(edge,)))
    for record in (
        certificate,
        replace(paths, exclusions=(unknown,)),
        replace(synthetic, state="missing"),
        replace(synthetic, events=(event,)),
        replace(synthetic, frontier=(edge, edge)),
        replace(synthetic, frontier=(replace(edge, target=unknown),)),
        replace(synthetic, inputs=(ir.Binding(1, ()),)),
        replace(observation, events=(replace(event, target=unknown),)),
    ):
        with pytest.raises(ValueError):
            check(record)

    (result,) = sample.results
    for memory in (
        replace(sample.memory, copies=((unknown,),)),
        replace(
            sample.memory, induction=(replace(result, access=replace(result.access, ordinal=7)),)
        ),
    ):
        with pytest.raises(ValueError):
            ir.encode(replace(sample, memory=memory))


def test_access_identity(sample):
    """Access role changes do not allocate a distinct ordinal."""
    (ins,) = sample.graph.instructions
    alias = replace(ins.accesses[0], role="other")
    duplicate = replace(ins, accesses=(*ins.accesses, alias))
    graph = replace(sample.graph, instructions=(duplicate,))
    with pytest.raises(ValueError, match="duplicate access key"):
        ir.encode(replace(sample, graph=graph))
