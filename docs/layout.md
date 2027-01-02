# Physical program layouts

`deity_informant_ir.layout` exposes immutable typed records, `encode(program) -> bytes`, `decode(bytes) -> Program` and `validate(program)`. The layout wire schema is 1. The program version identifies the input architecture's version. Attributes describe the architecture and optional target metadata.

Addresses, sizes and instruction extents count bytes. A function's header spans the half-open interval from its optional address to its entry. Its blocks contain contiguous operations, ordered by increasing PC within a block. Each operation specifies an extent, semantic kind, inputs, optional output, branch, text, known callee and possible immediate successor addresses. A location names a constant, local, global or stack operand. Its width and branch width count encoded bits. A branch has either a target address or a return value.

Header and operation extents plus nonempty data segments cover the entire image. Data cannot overlap any code or other data. Code may be shared by distinct functions. Providers should record competing interpretations, unexplained spans and unresolved references as issues with byte extents. The issue length may be zero for a point reference. Physical coverage does not prove absence of runtime code generation or undiscovered entry points.
