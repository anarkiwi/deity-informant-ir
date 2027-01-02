# Structured programs

The Python module `deity_informant_ir.structured` exchanges recovered control-flow graphs as version 1 JSON. Its entry point is a function name. An instruction snapshot and a structured program have separate codecs. Use `structured.encode` and `structured.decode` at the boundary.

A structured program is the output of a decompiler that has already recovered functions, such as a bytecode disassembler whose format declares its routines. It is not a second way to lift instructions. A package that decodes a CPU's or a virtual machine's instructions produces instruction effects through `Provider`, and deity-informant discovers, lifts and lowers them. No consumer in the lift reads a structured program in place of those effects, and a producer must not lower one to MLIR or C itself.

```python
from deity_informant_ir.structured import Block, Function, Op, Program, decode, encode

entry = Block("entry", (), (
    Op("constant", outputs=("answer",), attrs={"value": 42}),
    Op("return", ("answer",)),
))
program = Program("main", (Function("main", (entry,)),))
reloaded = decode(encode(program))
```

## Contract

- A program carries ordered functions, initial integer globals, disjoint nonempty byte regions, and scalar attributes. Data content is base64 in JSON. The version identifies this schema. A producer can carry source architecture and word conventions in attributes.
- The first block is the function entry. Its parameters are arguments in call order. Optional defaults cannot exceed that count. Function addresses and operation PCs preserve source provenance.
- Values are function-local SSA names. Block parameters and operation results define them. Each reachable use must be dominated by its definition. A block may only reference its own definitions after they have been computed.
- Blocks execute operations in order. Only their last operation transfers control. A jump takes one edge. A branch takes one condition and two edges in true, false order. Edge arguments execute as a parallel transfer to the destination parameters. A return supplies zero or one value. A halt accepts at most two operands. Terminators produce no local results.
- A direct call names its function through the `callee` attribute. Other operation names are extensible. The producer and consumer must agree on the semantics, arities, and attribute types of extensions. Consumers must reject unsupported operations. The codec checks structure and references, leaving these semantic checks to the consumer.

## Lowering SSA to mutable slots

Call `deity_informant_ir.allocation.plan(function, reserved=0)` after validation. Entry parameters use consecutive slots from zero. The optional reserved prefix prevents temporary values from reusing address-taken slots. Operation results can reuse slots of operands that die at that operation. All inputs must be consumed before any output is assigned. The allocator excludes results of `constant` operations, which the consumer must inline.

For each taken edge, `parallel_moves(edge, target_block, slots)` returns ordered pairs of destination and source. Integer operands denote slots and string sources name constants. A destination of `None` saves the source to a scratch word, and a source of `None` restores it. One scratch word suffices even for several independent cycles. The scratch must be distinct from the allocated slots.
