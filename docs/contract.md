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
INT_CARRY, INT_MULT, LOAD, STORE, BRANCH, CBRANCH, BRANCHIND, CALL, CALLIND, RETURN and
CALLOTHER, and the names SKIP and REPEAT. COPY, INT_ZEXT, LOAD, CBRANCH, BRANCHIND, CALL,
RETURN, SKIP and REPEAT take one input. BRANCH takes none. Other operations take two. A
discarded LOAD can take a second input as its predicate. Require outputs on COPY and integer
operations. Only LOAD and CALLOTHER allow an optional output. All other
operations have no output.

| Operation | Inputs | aux | Effect |
| --- | --- | --- | --- |
| BRANCH | | address | transfer |
| CBRANCH | condition | address | transfer where the condition is nonzero |
| BRANCHIND, RETURN | address | | transfer to a computed address |
| CALL | saved return address | address | transfer, and the instruction's end is a continuation |
| CALLIND | address, saved return address | | CALL to a computed address |
| SKIP | condition | count | where the condition is nonzero, continue after the next `count` operations of this instruction |
| REPEAT | condition | | where the condition is nonzero, suspend the instruction and resume at its own address |

A SKIP only moves forward and lands on an operation of its instruction, so `count` is at least 1
and less than the number of operations after the SKIP. A temporary that skipped operations
assign is undefined after them. Registers and memory carry a value out of skipped operations.
Accesses of skipped operations do not happen. An instruction is complete when it transfers
other than by REPEAT, so a count of instructions leaves out the steps that a REPEAT ends.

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
| `fetch_bytes` | bytes a consumer first supplies to decode one instruction |
| `address_bits` | width of an address in memory space `m` |
| `scalar_temporaries` | a temporary's offset numbers it and is not its first byte (default false) |

`effects(site, data)` is a static method and a pure function of its arguments. It returns an instruction at the given site whose bus operations each have one byte-wide access and whose last operation is a control transfer. Values live in `r`, in temporaries `u`, in constants `c` and in `m`.

The fetch accesses of an instruction cover the leading bytes that decide its operations, and a consumer that guards an instruction compares those bytes. Its spans cover the fetched bytes and any inline data that follows them, such as a string or a table that the operations read through LOAD. An instruction with inline data ends in a computed transfer and uses the end of its spans nowhere else, so that the unguarded bytes decide nothing. A consumer takes the end of the spans as a continuation when it discovers code.

When `data` ends before the instruction does, `effects` raises `deity_informant_ir.provider.Truncated`, a `ValueError`. The consumer asks again with more bytes, up to the end of memory, so `fetch_bytes` bounds only the first request.

`deity_informant_ir.provider.Builder` collects one instruction. A subclass declares `address_bits` and `pointer_bytes`. The base supplies `fetch`, `peek`, `inline`, `temp`, `op`, `move`, `mask`, `shift`, `join`, `zext`, `add`, `adjust`, `bus`, `load` and `store` in the builder's `byte_order`, `unless`, `repeat`, `finish` and `fall`. `part` is one byte of a value. The subclass adds what differs between CPUs: operand decoding, byte order, multi-byte bus order, stack discipline and I/O ports.

A provider must not emit MLIR or C, execute host code, or lift whole programs. Whole-program lifting belongs to deity-informant, C emission to deity-informant-emitc and LLVM IR to llvm-irbridge. A provider's package can also describe where a program's code and data lie as a [physical layout](layout.md), which is a record of the image and not a lift.

## Reference and conformance

`deity_informant_ir.reference` holds the executable meaning of an instruction, for every consumer. `check(instruction, data, provider)` requires the invariants above and returns a `Block` with the fetched bytes, the fall-through address, the access of each bus operation and `transfers()`. `decode(provider, memory, pc)` asks the provider with a growing window and checks the answer. `step(block, registers, bus, modulus)` runs one step and returns the next PC and whether the instruction is complete. `run(provider, memory, registers, entry, stop, limit=, inputs=)` is a whole reference machine over flat memory, whose port bus takes scripted bytes or a host function of the address and the accesses so far, and returns a `Result`. A consumer that lowers or compiles instructions compares itself with these and keeps no interpreter of its own.

`deity_informant_ir.testing.conform(provider, encodings)` checks a provider against this contract on the exact bytes of instructions it chooses: class facts, that effects are a function of the site and those bytes, spans and their wrap, fetches, bus accesses, temporaries, registers, transfers, `Truncated` for every shorter input, and that the reference executes each operation. It returns the count of each opcode seen, so a provider's test can also require its coverage. Both modules are Python only.

## Host boundary

The host owns what lies outside `m` and `r`: input, output, time, random draws and storage. It reaches an instruction only as bytes read from and written to accesses with role `port`. Whatever is a function of memory and registers is the instruction's own work. The host replaces memory or registers only between the runs it starts. An instruction that needs that, such as one that waits for input or restores a saved image, keeps what it must resume in registers and transfers to an address where the host stops the run. The host then changes the state and starts the next run, so no operation has an effect that the graph does not show. CALLOTHER stays reserved, and a consumer can refuse it.

## Compatibility

CALLIND, SKIP, REPEAT, inline data, `Truncated`, the reference and the conformance suite were added in 0.1.4 within version 1. No wire record changed shape. Every snapshot that an earlier release encodes still decodes to the same records, and a provider that uses none of them is unaffected. A snapshot that uses the new operations is rejected by an earlier release as an unknown opcode.
