//! Version 1 records, in the terminology of the wire contract.

use serde::de::{self, value::MapAccessDeserializer, MapAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};
use std::fmt;

// Serde's default struct and tagged enum decoders also accept positional arrays.
// Dispatch only JSON objects to those decoders, retaining duplicate keys.
macro_rules! object {
    ($name:ident, $shape:item, $convert:expr) => {
        impl<'de> Deserialize<'de> for $name {
            fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
                struct Object;
                impl<'de> Visitor<'de> for Object {
                    type Value = $name;
                    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                        f.write_str(concat!(stringify!($name), " object"))
                    }
                    fn visit_map<A: MapAccess<'de>>(self, map: A) -> Result<$name, A::Error> {
                        $shape
                        let fields = Fields::deserialize(MapAccessDeserializer::new(map))?;
                        Ok(($convert)(fields))
                    }
                }
                d.deserialize_map(Object)
            }
        }
    };
}

macro_rules! record {
    ($name:ident { $($field:ident: $ty:ty),+ $(,)? }) => {
        #[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize)]
        pub struct $name { $(pub $field: $ty),+ }

        object!($name,
            #[derive(Deserialize)]
            #[serde(deny_unknown_fields)]
            struct Fields { $($field: $ty),+ },
            |Fields { $($field),+ }| $name { $($field),+ }
        );
    };
    (enum $name:ident { $($variant:ident { $($field:ident: $ty:ty),+ $(,)? }),+ $(,)? }) => {
        #[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize)]
        #[serde(tag = "kind", rename_all = "snake_case")]
        pub enum $name { $($variant { $($field: $ty),+ }),+ }

        object!($name,
            #[derive(Deserialize)]
            #[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
            enum Fields { $($variant { $($field: $ty),+ }),+ },
            |fields| match fields {
                $(Fields::$variant { $($field),+ } => $name::$variant { $($field),+ }),+
            }
        );
    };
}

macro_rules! literals {
    ($name:ident { $($variant:ident => $text:literal),+ $(,)? }) => {
        #[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize)]
        pub enum $name { $(#[serde(rename = $text)] $variant),+ }
        impl<'de> Deserialize<'de> for $name {
            fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
                match String::deserialize(d)?.as_str() {
                    $($text => Ok(Self::$variant),)+
                    name => Err(de::Error::unknown_variant(name, &[$($text),+])),
                }
            }
        }
    };
}

literals!(Direction { Read => "read", Write => "write", Fetch => "fetch" });
literals!(Opcode {
    Copy => "COPY", IntZext => "INT_ZEXT", IntAdd => "INT_ADD",
    IntSub => "INT_SUB", IntAnd => "INT_AND", IntOr => "INT_OR",
    IntXor => "INT_XOR", IntLeft => "INT_LEFT", IntRight => "INT_RIGHT",
    IntEqual => "INT_EQUAL", IntNotEqual => "INT_NOTEQUAL", IntLess => "INT_LESS",
    IntLessEqual => "INT_LESSEQUAL", IntCarry => "INT_CARRY", IntMult => "INT_MULT",
    Load => "LOAD", Store => "STORE", Branch => "BRANCH", CBranch => "CBRANCH",
    BranchInd => "BRANCHIND", Call => "CALL", CallInd => "CALLIND", Return => "RETURN",
    CallOther => "CALLOTHER", Skip => "SKIP", Repeat => "REPEAT",
});

record!(Snapshot {
    version: u32, scope: Scope, graph: Graph, evidence: Vec<Evidence>,
    results: Vec<ResultFact>, memory: Option<MemoryInput>, correspondence: Vec<Occurrence>,
});
record!(Scope {
    cpu: String, image: String, states: Vec<State>, entries: Vec<Entry>,
    volatile: Vec<Span>, sensitive: Vec<Address>, mapping: String, devices: String,
    driver: String, interrupts: String, horizon: Horizon,
});
record!(State {
    label: String,
    image: String
});
record!(Entry { pc: Address, assumptions: Vec<Binding> });
record!(Binding { register: u32, values: Vec<u64> });

record!(
    enum Horizon {
        Finite { calls: Vec<u64> },
        Closure { proof: String },
    }
);

record!(Address {
    space: String,
    offset: u64
});
record!(Span {
    start: Address,
    length: u64
});
record!(Graph { revision: String, instructions: Vec<Instruction>, edges: Vec<Edge> });
record!(Site {
    pc: Address,
    mapping: String,
    variant: u32
});
record!(Instruction {
    site: Site, bytes: Vec<Span>, operations: Vec<Op>, accesses: Vec<Access>,
});
record!(Op { opcode: Opcode, inputs: Vec<Value>, output: Option<Value>, aux: Option<u64> });
record!(Value { space: String, offset: u64, width: u16, origins: Vec<Address> });
record!(Access {
    operation: u32, ordinal: u32, direction: Direction, role: String, width: u16,
    address: Value, modulus: Option<u64>, base: Option<Address>, index: Option<Value>,
    backing: Option<Address>,
});
record!(AccessKey {
    site: Site,
    operation: u32,
    ordinal: u32
});
record!(Edge {
    source: Site, ordinal: u32, transfer: String, target: Option<Site>,
    reason: Option<String>, context: Vec<Site>,
});
record!(ResultFact {
    access: AccessKey, premises: Vec<String>, value: Domain, sources: Vec<AccessKey>,
});

record!(
    enum Domain {
        Unknown { reason: String },
        Exact { values: Vec<u64> },
        Bounds { low: u64, high: u64 },
        Alternatives { rows: Vec<Vec<u64>> },
        Refused { reason: String },
    }
);

record!(Occurrence { output: String, sources: Vec<AccessKey> });
record!(MemoryInput {
    revision: String, states: Vec<MemoryState>, writes: Vec<AccessKey>,
    copies: Vec<Vec<Site>>, induction: Vec<ResultFact>, declarations: Vec<Span>,
});
record!(MemoryState { label: String, immutable: Vec<Span>, values: Vec<Cell> });
record!(Cell {
    address: Address,
    value: u8
});

record!(
    enum Evidence {
        Observation {
            events: Vec<Event>,
        },
        CertifiedFacts {
            certificate: String,
            events: Vec<Event>,
        },
        SyntheticResult {
            state: String,
            inputs: Vec<Binding>,
            round: u32,
            frontier: Vec<Edge>,
            events: Vec<Event>,
        },
        PathFacts {
            certificate: String,
            exclusions: Vec<Site>,
            events: Vec<Event>,
        },
    }
);

record!(Event {
    state: String, site: Site, effect: String, access: Option<AccessKey>,
    target: Option<Site>, value: Option<u64>,
});
