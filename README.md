# Deity Informant IR

Typed program snapshots for Rust and Python. The [version 1 contract](docs/contract.md) covers instruction effects, evidence, analysis, memory and source correspondence. Each language can validate and exchange records independently.
Python also supports [structured programs](docs/structured.md) with block arguments, SSA values and branch edges.
The Python [layout IR](docs/layout.md) represents fixed addresses and physical operand locations.

Install the Python package with `pip install deity-informant-ir`. To use this checkout, run `pip install -e '.[dev]'` and read the [synthetic fixture](tests/fixture.json).

```python
from pathlib import Path
from deity_informant_ir import decode, encode

snapshot = decode(Path("tests/fixture.json").read_bytes())
wire = encode(snapshot)
snapshot.require_compatible(decode(wire))
```

Use the Rust crate as a path dependency or pin a Git revision. Run the interoperability suite on Linux with Python 3.12 or later and stable Rust.

```sh
cargo test --locked
cargo build --locked --example roundtrip
DI_IR_ROUNDTRIP="$PWD/target/debug/examples/roundtrip" pytest -n auto --dist=worksteal
```

Instruction providers subclass `Provider` as the [contract](docs/contract.md#providers) describes, and test themselves with the [reference interpreter and conformance suite](docs/contract.md#reference-and-conformance). See [provider responsibilities](docs/contract.md#services) and [source attribution](NOTICE).
