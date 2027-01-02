"""Immutable program analysis records and the version 1 snapshot codec."""

from collections.abc import Sequence
from enum import StrEnum
from itertools import chain, pairwise
import json
from typing import Annotated, Literal, Protocol

import msgspec

VERSION = 1
_U64_MAX = (1 << 64) - 1
_HEX = frozenset("0123456789abcdef")
_U8 = Annotated[int, msgspec.Meta(ge=0, le=255)]
_U32 = Annotated[int, msgspec.Meta(ge=0, le=0xFFFFFFFF)]
_Width = Annotated[int, msgspec.Meta(ge=1, le=65535)]
_Positive = Annotated[int, msgspec.Meta(ge=1)]
_Text = Annotated[str, msgspec.Meta(min_length=1)]
_Digest = Annotated[str, msgspec.Meta(min_length=64, max_length=64)]


class _Record(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    """All sequences in a decoded snapshot are tuples."""


class Address(_Record):
    space: _Text
    offset: int


class Span(_Record):
    start: Address
    length: _Positive

    def __post_init__(self):
        if self.start.offset + self.length - 1 > _U64_MAX:
            raise ValueError("span exceeds address space")


class State(_Record):
    label: _Text
    image: _Digest


class Binding(_Record):
    register: _U32
    values: tuple[int, ...]


class Entry(_Record):
    pc: Address
    assumptions: tuple[Binding, ...]


class Finite(_Record, tag="finite", tag_field="kind"):
    calls: tuple[int, ...]


class Closure(_Record, tag="closure", tag_field="kind"):
    proof: _Digest


Horizon = Finite | Closure


class Scope(_Record):
    cpu: _Text
    image: _Digest
    states: tuple[State, ...]
    entries: tuple[Entry, ...]
    volatile: tuple[Span, ...]
    sensitive: tuple[Address, ...]
    mapping: _Text
    devices: _Text
    driver: _Text
    interrupts: _Text
    horizon: Horizon


class Site(_Record):
    pc: Address
    mapping: _Text
    variant: _U32


class Value(_Record):
    space: _Text
    offset: int
    width: _Width
    origins: tuple[Address, ...]


class Opcode(StrEnum):
    COPY = "COPY"
    INT_ZEXT = "INT_ZEXT"
    INT_ADD = "INT_ADD"
    INT_SUB = "INT_SUB"
    INT_AND = "INT_AND"
    INT_OR = "INT_OR"
    INT_XOR = "INT_XOR"
    INT_LEFT = "INT_LEFT"
    INT_RIGHT = "INT_RIGHT"
    INT_EQUAL = "INT_EQUAL"
    INT_NOTEQUAL = "INT_NOTEQUAL"
    INT_LESS = "INT_LESS"
    INT_LESSEQUAL = "INT_LESSEQUAL"
    INT_CARRY = "INT_CARRY"
    INT_MULT = "INT_MULT"
    LOAD = "LOAD"
    STORE = "STORE"
    BRANCH = "BRANCH"
    CBRANCH = "CBRANCH"
    BRANCHIND = "BRANCHIND"
    CALL = "CALL"
    CALLIND = "CALLIND"
    RETURN = "RETURN"
    CALLOTHER = "CALLOTHER"
    SKIP = "SKIP"
    REPEAT = "REPEAT"


_UNARY = {"COPY", "INT_ZEXT", "LOAD", "CBRANCH", "BRANCHIND", "CALL", "RETURN", "SKIP", "REPEAT"}


class Op(_Record):
    opcode: Opcode
    inputs: tuple[Value, ...]
    output: Value | None = None
    aux: int | None = None

    def __post_init__(self):
        arity = 0 if self.opcode == "BRANCH" else 1 if self.opcode in _UNARY else 2
        predicate = self.opcode == "LOAD" and self.output is None and len(self.inputs) == 2
        if len(self.inputs) != arity and not predicate:
            raise ValueError(f"invalid input count for {self.opcode}")
        if self.opcode not in ("LOAD", "CALLOTHER"):
            required = self.opcode == "COPY" or self.opcode.startswith("INT_")
            if required != (self.output is not None):
                raise ValueError(f"invalid output for {self.opcode}")


class Access(_Record):
    operation: _U32
    ordinal: _U32
    direction: Literal["read", "write", "fetch"]
    role: _Text
    width: _Width
    address: Value
    modulus: _Positive | None = None
    base: Address | None = None
    index: Value | None = None
    backing: Address | None = None


class AccessKey(_Record):
    site: Site
    operation: _U32
    ordinal: _U32


class Instruction(_Record):
    site: Site
    bytes: tuple[Span, ...]
    operations: tuple[Op, ...]
    accesses: tuple[Access, ...]

    def __post_init__(self):
        for index, op in enumerate(self.operations):
            if op.opcode == "SKIP" and not 0 < (op.aux or 0) < len(self.operations) - index - 1:
                raise ValueError("a skip needs a later operation to continue at")


class Edge(_Record, kw_only=True):
    source: Site
    ordinal: _U32
    transfer: _Text
    target: Site | None = None
    reason: _Text | None = None
    context: tuple[Site, ...]


class Graph(_Record):
    revision: _Digest
    instructions: tuple[Instruction, ...]
    edges: tuple[Edge, ...]


class Unknown(_Record, tag="unknown", tag_field="kind"):
    reason: _Text


class Exact(_Record, tag="exact", tag_field="kind"):
    values: tuple[int, ...]


class Bounds(_Record, tag="bounds", tag_field="kind"):
    low: int
    high: int


class Alternatives(_Record, tag="alternatives", tag_field="kind"):
    rows: tuple[tuple[int, ...], ...]


class Refused(_Record, tag="refused", tag_field="kind"):
    reason: _Text


Domain = Unknown | Exact | Bounds | Alternatives | Refused


class ResultFact(_Record):
    access: AccessKey
    premises: tuple[_Text, ...]
    value: Domain
    sources: tuple[AccessKey, ...]


class Occurrence(_Record):
    output: _Text
    sources: tuple[AccessKey, ...]


class Cell(_Record):
    address: Address
    value: _U8


class MemoryState(_Record):
    label: _Text
    immutable: tuple[Span, ...]
    values: tuple[Cell, ...]


class MemoryInput(_Record):
    revision: _Digest
    states: tuple[MemoryState, ...]
    writes: tuple[AccessKey, ...]
    copies: tuple[tuple[Site, ...], ...]
    induction: tuple[ResultFact, ...]
    declarations: tuple[Span, ...]


class Event(_Record):
    state: _Text
    site: Site
    effect: _Text
    access: AccessKey | None = None
    target: Site | None = None
    value: int | None = None


class Observation(_Record, tag="observation", tag_field="kind"):
    events: tuple[Event, ...]


class CertifiedFacts(_Record, tag="certified_facts", tag_field="kind"):
    certificate: _Digest
    events: tuple[Event, ...]


class SyntheticResult(_Record, tag="synthetic_result", tag_field="kind"):
    state: _Text
    inputs: tuple[Binding, ...]
    round: _U32
    frontier: tuple[Edge, ...]
    events: tuple[Event, ...]


class PathFacts(_Record, tag="path_facts", tag_field="kind"):
    certificate: _Digest
    exclusions: tuple[Site, ...]
    events: tuple[Event, ...]


Evidence = Observation | CertifiedFacts | SyntheticResult | PathFacts


class Snapshot(_Record, kw_only=True):
    version: _U32
    scope: Scope
    graph: Graph
    evidence: tuple[Evidence, ...]
    results: tuple[ResultFact, ...]
    memory: MemoryInput | None = None
    correspondence: tuple[Occurrence, ...]

    def require_compatible(self, other: "Snapshot") -> None:
        if self.version != VERSION or other.version != VERSION:
            raise ValueError("unsupported version")
        if self.scope != other.scope:
            raise ValueError("different scope")
        if self.graph != other.graph:
            raise ValueError("different graph")


class InstructionEffects(Protocol):
    def effects(self, site: Site, data: bytes) -> Instruction: ...


class BatchExecution(Protocol):
    def execute(self, scope: Scope, states: Sequence[State]) -> Sequence[Event]: ...


def _unique(values, name):
    seen = set()
    for value in values:
        if value in seen:
            raise ValueError(f"duplicate {name}")
        seen.add(value)
    return seen


def _ordered(rows):
    if any(a >= b for a, b in pairwise(rows)):
        raise ValueError("values must be strictly increasing")


def _bindings(items):
    _unique((item.register for item in items), "register")
    for item in items:
        if not item.values:
            raise ValueError("empty binding")
        _ordered(item.values)


def _edges(edges, sites):
    _unique(((edge.source, edge.ordinal) for edge in edges), "edge ordinal")
    for edge in edges:
        if (edge.reason is None) == (edge.target is None):
            raise ValueError("an edge needs exactly one target or reason")
        if edge.source not in sites or any(site not in sites for site in edge.context):
            raise ValueError("unknown edge source or context")
        if edge.target is not None and edge.target not in sites:
            raise ValueError("unknown edge target")


def _results(results, accesses):
    for fact in results:
        if fact.access not in accesses or any(key not in accesses for key in fact.sources):
            raise ValueError("unknown result access")
        domain = fact.value
        if isinstance(domain, Bounds) and domain.low > domain.high:
            raise ValueError("reversed bounds")
        if isinstance(domain, Exact):
            _ordered(domain.values)
        if isinstance(domain, Alternatives):
            rows = domain.rows
            if not rows or not rows[0] or any(len(r) != len(rows[0]) for r in rows):
                raise ValueError("expected nonempty rectangular alternatives")
            _ordered(rows)


def _evidence(records, states, sites, accesses):
    certificates = _unique(
        (r.certificate for r in records if isinstance(r, CertifiedFacts)), "certificate"
    )
    for record in records:
        if isinstance(record, SyntheticResult):
            if record.state not in states:
                raise ValueError("unknown synthetic state")
            _bindings(record.inputs)
            _edges(record.frontier, sites)
        if isinstance(record, PathFacts):
            if record.certificate not in certificates:
                raise ValueError("missing certificate")
            if any(site not in sites for site in record.exclusions):
                raise ValueError("unknown path exclusion")
        for event in record.events:
            if event.state not in states or event.site not in sites:
                raise ValueError("unknown event state or site")
            if isinstance(record, SyntheticResult) and record.state != event.state:
                raise ValueError("event outside synthetic state")
            if event.target is not None and event.target not in sites:
                raise ValueError("unknown event target")
            key = event.access
            if key is not None and (key.site != event.site or key not in accesses):
                raise ValueError("invalid event access")


def _digests(snapshot):
    """Each digest of a snapshot that no other one has to equal."""
    scope = snapshot.scope
    yield from (scope.image, snapshot.graph.revision, *(state.image for state in scope.states))
    if isinstance(scope.horizon, Closure):
        yield scope.horizon.proof
    yield from (r.certificate for r in snapshot.evidence if isinstance(r, CertifiedFacts))


def _validate(snapshot):
    if snapshot.version != VERSION:
        raise ValueError("unsupported version")
    if not _HEX.issuperset(chain.from_iterable(_digests(snapshot))):
        raise ValueError("invalid digest")
    scope, graph, memory = snapshot.scope, snapshot.graph, snapshot.memory
    labels = tuple(s.label for s in scope.states)
    states = _unique(labels, "state")
    if not states or not scope.entries:
        raise ValueError("scope needs states and entries")
    if isinstance(scope.horizon, Finite) and len(scope.horizon.calls) != len(states):
        raise ValueError("expected one call count per state")
    for entry in scope.entries:
        _bindings(entry.assumptions)
    sites = _unique((ins.site for ins in graph.instructions), "site")
    accesses = {}
    for ins in graph.instructions:
        for access in ins.accesses:
            key = AccessKey(ins.site, access.operation, access.ordinal)
            if access.operation >= len(ins.operations):
                raise ValueError("invalid operation index")
            if key in accesses:
                raise ValueError("duplicate access key")
            accesses[key] = access.direction
    _edges(graph.edges, sites)
    _evidence(snapshot.evidence, states, sites, accesses)
    _results(snapshot.results, accesses)
    if memory is not None:
        if memory.revision != graph.revision or tuple(s.label for s in memory.states) != labels:
            raise ValueError("memory revision or states disagree")
        if any(accesses.get(key) != "write" for key in memory.writes):
            raise ValueError("invalid memory write")
        if any(site not in sites for group in memory.copies for site in group):
            raise ValueError("unknown copy site")
        _results(memory.induction, accesses)
    _unique((item.output for item in snapshot.correspondence), "output")
    for item in snapshot.correspondence:
        if not item.sources or any(key not in accesses for key in item.sources):
            raise ValueError("invalid occurrence sources")


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def _uint(text):
    if text.startswith("-") or (value := int(text)) > _U64_MAX:
        raise ValueError("expected unsigned 64-bit integer")
    return value


def decode(data: bytes) -> Snapshot:
    """Check duplicate keys, u64 limits and escaped lone surrogates before constructing typed
    records."""
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=_object, parse_int=_uint)
    if b"\\u" in data:
        json.dumps(obj, ensure_ascii=False).encode("utf-8")
    snapshot = msgspec.convert(obj, type=Snapshot)
    _validate(snapshot)
    return snapshot


def encode(snapshot: Snapshot) -> bytes:
    """Canonicalize a snapshot, also checking records constructed directly in Python."""
    if not isinstance(snapshot, Snapshot):
        raise ValueError("expected Snapshot")
    try:
        data = msgspec.json.encode(snapshot, order="sorted")
    except TypeError as exc:
        raise ValueError("invalid snapshot field") from exc
    if decode(data) != snapshot:
        raise ValueError("expected immutable snapshot records")
    return data


from .provider import Provider  # pylint: disable=wrong-import-position,cyclic-import
