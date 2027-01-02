# Version 1 wire contract

The same immutable snapshot is exchanged by Rust and Python. Encode JSON as compact UTF-8 with keys sorted recursively by Unicode scalar value, decimal integers, no final newline and no ASCII escaping of non-ASCII characters. Accept any object field order. Reject duplicate and unknown fields, unsupported versions, floats and invalid references. All fields are required except nullable fields, whose canonical encoding always includes null for absence.

The following notation uses u8, u16, u32 and u64 for unsigned integers, str for nonempty strings, digest for 64 lowercase hexadecimal characters, [T] for ordered sequences, T? for nullable fields, and vertical bars for literal string alternatives. Tagged alternatives have an inline string field named kind, written before their remaining fields below. Empty alternatives contain only kind.

```
Snapshot(version:u32, scope:Scope, graph:Graph, evidence:[Evidence], results:[ResultFact],
         memory:MemoryInput?, correspondence:[Occurrence])
Scope(cpu:str, image:digest, states:[State], entries:[Entry], volatile:[Span],
      sensitive:[Address], mapping:str, devices:str, driver:str, interrupts:str, horizon:Horizon)
State(label:str, image:digest)
Entry(pc:Address, assumptions:[Binding])
Binding(register:u32, values:[u64])
Horizon = finite(calls:[u64]) | closure(proof:digest)
Address(space:str, offset:u64)
Span(start:Address, length:u64)
Graph(revision:digest, instructions:[Instruction], edges:[Edge])
Site(pc:Address, mapping:str, variant:u32)
Instruction(site:Site, bytes:[Span], operations:[Op], accesses:[Access])
Op(opcode:Opcode, inputs:[Value], output:Value?, aux:u64?)
Value(space:str, offset:u64, width:u16, origins:[Address])
Access(operation:u32, ordinal:u32, direction:read|write|fetch, role:str, width:u16,
       address:Value, modulus:u64?, base:Address?, index:Value?, backing:Address?)
AccessKey(site:Site, operation:u32, ordinal:u32)
Edge(source:Site, ordinal:u32, transfer:str, target:Site?, reason:str?, context:[Site])
ResultFact(access:AccessKey, premises:[str], value:Domain, sources:[AccessKey])
Domain = unknown(reason:str) | exact(values:[u64]) | bounds(low:u64, high:u64)
       | alternatives(rows:[[u64]]) | refused(reason:str)
Occurrence(output:str, sources:[AccessKey])
MemoryInput(revision:digest, states:[MemoryState], writes:[AccessKey], copies:[[Site]],
            induction:[ResultFact], declarations:[Span])
MemoryState(label:str, immutable:[Span], values:[Cell])
Cell(address:Address, value:u8)
Evidence = observation(events:[Event])
         | certified_facts(certificate:digest, events:[Event])
         | synthetic_result(state:str, inputs:[Binding], round:u32, frontier:[Edge], events:[Event])
         | path_facts(certificate:digest, exclusions:[Site], events:[Event])
Event(state:str, site:Site, effect:str, access:AccessKey?, target:Site?, value:u64?)
```

Use the P-Code names COPY, INT_ZEXT, INT_ADD, INT_SUB, INT_AND, INT_OR, INT_XOR,
INT_LEFT, INT_RIGHT, INT_EQUAL, INT_NOTEQUAL, INT_LESS, INT_LESSEQUAL,
INT_CARRY, INT_MULT, LOAD, STORE, BRANCH, CBRANCH, BRANCHIND, CALL, RETURN and
CALLOTHER. COPY, INT_ZEXT, LOAD, CBRANCH, BRANCHIND, CALL and RETURN take one
input. BRANCH takes none. Other operations take two. A discarded LOAD can
take a second input as its predicate. Require outputs on COPY and integer
operations. Only LOAD and CALLOTHER allow an optional output. All other
operations have no output.

## Invariants

* Require a nonempty list of uniquely labeled states and at least one entry. Finite call counts follow state order with exactly one count per state. Register bindings have distinct IDs and strictly increasing nonempty value sets. Exact sets are strictly increasing and can be empty. Bounds are inclusive and ordered. Correlated alternatives have nonempty rectangular rows in strictly increasing lexicographic order.
* Require nonzero widths, moduli and span lengths. The last byte of each span must fit u64. Operation indices are zero-based. Instruction sites, access keys and outgoing edge ordinals per source are unique. Each access references an existing operation in its instruction. An edge has exactly one of target and reason. Resolve every site and access key in the snapshot against its graph, including contexts, evidence, memory and correspondence. Events name an existing state and any referenced access belongs to the event site.
* Each certificate occurs at most once as certified_facts. Path facts require a certified_facts record in this snapshot with the same certificate. The synthetic state must exist. Memory revision equals graph revision and memory state labels match scope in order. Occurrence output IDs are unique with nonempty sources. Joining snapshots requires equality of the full scope and graph. Preserve list order. Producers must sort sets and issue stable variant and ordinal IDs.
* Memory writes reference write accesses. Each synthetic record has its own edge ordinal namespace per source. Its events belong to the selected state. An alternatives domain has at least one row.

## Services

An instruction provider resolves a site and a byte slice to one instruction through `InstructionEffects.effects`, and subclasses `Provider` as described under [Providers](#providers). A batch provider implements `BatchExecution.execute` over a scope and the requested ordered states. It resolves images, device bindings and the driver in its own environment. The caller receives ordered events. A missing input or unsupported effect is an error. Providers must never infer a certificate from missing observations.

Space and role names belong to the provider. Address offsets are byte offsets and widths count bytes. Entry bindings constrain the provider's numerical register identifiers. Access identity depends on the original instruction, operation and ordinal. Different output occurrences can refer to the same original access. Image and revision digests identify externally supplied data. The codec validates syntax and consistency. An adapter that supplies an image must verify its digest separately.

## Providers

A new instruction provider subclasses `deity_informant_ir.Provider`. The `InstructionEffects` protocol remains for existing callers, and every `Provider` satisfies it. The base classes are Python only and the Rust crate has no counterpart.

A provider owns the decoding of one CPU's instructions and these class attributes, which are checked when the subclass is defined:

| Attribute | Meaning |
| --- | --- |
| `name` | CPU name of a scope |
| `register_bytes` | size of register space `r` |
| `fetch_bytes` | bytes a consumer supplies to decode one instruction |
| `address_bits` | width of an address in memory space `m` |
| `scalar_temporaries` | a temporary's offset numbers it and is not its first byte (default false) |

`effects(site, data)` is a static method and a pure function of its arguments. It returns an instruction at the given site whose spans and fetch accesses cover the bytes it consumed, whose bus operations each have one byte-wide access and whose last operation is a control transfer. Values live in `r`, in temporaries `u`, in constants `c` and in `m`.

`deity_informant_ir.provider.Builder` collects one instruction. A subclass declares `address_bits` and `pointer_bytes`. The base supplies `fetch`, `temp`, `op`, `move`, `mask`, `shift`, `join`, `bus`, `finish` and `fall`. The subclass adds what differs between CPUs: operand decoding, byte order, multi-byte bus order, stack discipline and I/O ports.

A provider must not emit MLIR or C, execute host code, or lay out whole programs. Whole-program lifting belongs to deity-informant, C emission to deity-informant-emitc and LLVM IR to llvm-irbridge.
