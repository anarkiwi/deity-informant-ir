//! Local shape checks and snapshot-wide identity resolution.

use crate::*;
use serde::de::Error as _;
use std::collections::{HashMap, HashSet};

type Check = Result<(), Error>;

fn require(ok: bool, message: &str) -> Check {
    if ok {
        Ok(())
    } else {
        Err(Error::custom(message))
    }
}

fn name(s: &str) -> Check {
    require(!s.is_empty(), "empty name or reason")
}

fn digest(s: &str) -> Check {
    require(
        s.len() == 64
            && s.bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)),
        "invalid digest",
    )
}

fn increasing<T: Ord>(values: &[T]) -> bool {
    values.windows(2).all(|pair| pair[0] < pair[1])
}

fn spans(list: &[Span]) -> Check {
    for span in list {
        name(&span.start.space)?;
        require(
            span.length > 0 && span.start.offset.checked_add(span.length - 1).is_some(),
            "empty or overflowing span",
        )?;
    }
    Ok(())
}

fn bindings(list: &[Binding]) -> Check {
    let mut ids = HashSet::new();
    for b in list {
        require(ids.insert(b.register), "duplicate register binding")?;
        require(
            !b.values.is_empty() && increasing(&b.values),
            "invalid binding values",
        )?;
    }
    Ok(())
}

fn value(v: &Value) -> Check {
    name(&v.space)?;
    require(v.width > 0, "zero value width")?;
    v.origins.iter().try_for_each(|a| name(&a.space))
}

impl Op {
    fn validate(&self) -> Check {
        use Opcode::*;
        let n = match self.opcode {
            Branch => 0,
            Copy | IntZext | CBranch | BranchInd | Call | Return | Skip | Repeat => 1,
            Load if self.output.is_none() && self.inputs.len() == 2 => 2,
            Load => 1,
            _ => 2,
        };
        require(self.inputs.len() == n, "invalid operation input count")?;
        let output = match self.opcode {
            Load | CallOther => true,
            Store | Branch | CBranch | BranchInd | Call | CallInd | Return | Skip | Repeat => {
                self.output.is_none()
            }
            _ => self.output.is_some(),
        };
        require(output, "invalid operation output")?;
        self.inputs.iter().chain(&self.output).try_for_each(value)
    }
}

impl Scope {
    fn labels(&self) -> Result<HashSet<&str>, Error> {
        for s in [
            &self.cpu,
            &self.mapping,
            &self.devices,
            &self.driver,
            &self.interrupts,
        ] {
            name(s)?;
        }
        digest(&self.image)?;
        require(
            !self.entries.is_empty() && !self.states.is_empty(),
            "missing entries or states",
        )?;
        let mut labels = HashSet::new();
        for s in &self.states {
            name(&s.label)?;
            digest(&s.image)?;
            require(labels.insert(s.label.as_str()), "duplicate state")?;
        }
        for e in &self.entries {
            name(&e.pc.space)?;
            bindings(&e.assumptions)?;
        }
        spans(&self.volatile)?;
        for address in &self.sensitive {
            name(&address.space)?;
        }
        match &self.horizon {
            Horizon::Finite { calls } => require(
                calls.len() == self.states.len(),
                "call count must match states",
            )?,
            Horizon::Closure { proof } => digest(proof)?,
        }
        Ok(labels)
    }
}

struct Index<'a> {
    states: HashSet<&'a str>,
    sites: HashSet<&'a Site>,
    accesses: HashMap<(&'a Site, u32, u32), Direction>,
}

impl<'a> Index<'a> {
    fn new(snapshot: &'a Snapshot) -> Result<Self, Error> {
        let graph = &snapshot.graph;
        digest(&graph.revision)?;
        let mut index = Self {
            states: snapshot.scope.labels()?,
            sites: HashSet::new(),
            accesses: HashMap::new(),
        };
        for insn in &graph.instructions {
            let site = &insn.site;
            name(&site.pc.space)?;
            name(&site.mapping)?;
            require(index.sites.insert(site), "duplicate instruction site")?;
            spans(&insn.bytes)?;
            insn.operations.iter().try_for_each(Op::validate)?;
            for (at, op) in insn.operations.iter().enumerate() {
                let left = (insn.operations.len() - at - 1) as u64;
                require(
                    op.opcode != Opcode::Skip || op.aux.is_some_and(|n| 0 < n && n < left),
                    "a skip needs a later operation to continue at",
                )?;
            }
            for a in &insn.accesses {
                require(
                    (a.operation as usize) < insn.operations.len(),
                    "invalid operation index",
                )?;
                let key = (site, a.operation, a.ordinal);
                require(
                    index.accesses.insert(key, a.direction).is_none(),
                    "duplicate access",
                )?;
                name(&a.role)?;
                require(
                    a.width > 0 && a.modulus != Some(0),
                    "zero access width or modulus",
                )?;
                value(&a.address)?;
                if let Some(v) = &a.index {
                    value(v)?;
                }
                for addr in a.base.iter().chain(&a.backing) {
                    name(&addr.space)?;
                }
            }
        }
        index.edges(&graph.edges)?;
        Ok(index)
    }

    fn site(&self, s: &Site) -> Check {
        require(self.sites.contains(s), "unknown site")
    }

    fn access(&self, a: &AccessKey) -> Result<Direction, Error> {
        self.accesses
            .get(&(&a.site, a.operation, a.ordinal))
            .copied()
            .ok_or_else(|| Error::custom("unknown access"))
    }

    fn sources(&self, keys: &[AccessKey]) -> Check {
        for a in keys {
            self.access(a)?;
        }
        Ok(())
    }

    fn edges(&self, edges: &[Edge]) -> Check {
        let mut ids = HashSet::new();
        for e in edges {
            name(&e.transfer)?;
            require(ids.insert((&e.source, e.ordinal)), "duplicate edge ordinal")?;
            self.site(&e.source)?;
            match (&e.target, &e.reason) {
                (Some(s), None) => self.site(s)?,
                (None, Some(reason)) => name(reason)?,
                _ => return Err(Error::custom("expected exactly one edge target or reason")),
            }
            for s in &e.context {
                self.site(s)?;
            }
        }
        Ok(())
    }

    fn fact(&self, f: &ResultFact) -> Check {
        self.access(&f.access)?;
        self.sources(&f.sources)?;
        for p in &f.premises {
            name(p)?;
        }
        match &f.value {
            Domain::Unknown { reason } | Domain::Refused { reason } => name(reason),
            Domain::Exact { values } => require(increasing(values), "unordered exact set"),
            Domain::Bounds { low, high } => require(low <= high, "inverted bounds"),
            Domain::Alternatives { rows } => require(
                rows.first()
                    .is_some_and(|r| !r.is_empty() && rows.iter().all(|row| row.len() == r.len()))
                    && increasing(rows),
                "invalid alternatives",
            ),
        }
    }

    fn evidence(&self, list: &[Evidence]) -> Check {
        let mut certs = HashSet::new();
        for e in list {
            if let Evidence::CertifiedFacts { certificate, .. } = e {
                digest(certificate)?;
                require(certs.insert(certificate), "duplicate certificate")?;
            }
        }
        for e in list {
            let events = match e {
                Evidence::Observation { events } | Evidence::CertifiedFacts { events, .. } => {
                    events
                }
                Evidence::PathFacts {
                    certificate,
                    exclusions,
                    events,
                } => {
                    require(certs.contains(certificate), "unknown certificate")?;
                    for s in exclusions {
                        self.site(s)?;
                    }
                    events
                }
                Evidence::SyntheticResult {
                    state,
                    inputs,
                    frontier,
                    events,
                    ..
                } => {
                    require(
                        self.states.contains(state.as_str()),
                        "unknown synthetic state",
                    )?;
                    require(
                        events.iter().all(|e| e.state == *state),
                        "synthetic event state mismatch",
                    )?;
                    bindings(inputs)?;
                    self.edges(frontier)?;
                    events
                }
            };
            for event in events {
                name(&event.effect)?;
                require(
                    self.states.contains(event.state.as_str()),
                    "unknown event state",
                )?;
                self.site(&event.site)?;
                if let Some(s) = &event.target {
                    self.site(s)?;
                }
                if let Some(k) = &event.access {
                    require(k.site == event.site, "event access site mismatch")?;
                    self.access(k)?;
                }
            }
        }
        Ok(())
    }

    fn memory(&self, m: &MemoryInput, snapshot: &Snapshot) -> Check {
        require(
            m.revision == snapshot.graph.revision,
            "memory graph revision mismatch",
        )?;
        require(
            m.states
                .iter()
                .map(|s| &s.label)
                .eq(snapshot.scope.states.iter().map(|s| &s.label)),
            "memory state mismatch",
        )?;
        for state in &m.states {
            spans(&state.immutable)?;
            for cell in &state.values {
                name(&cell.address.space)?;
            }
        }
        for w in &m.writes {
            require(self.access(w)? == Direction::Write, "expected write access")?;
        }
        for site in m.copies.iter().flatten() {
            self.site(site)?;
        }
        for f in &m.induction {
            self.fact(f)?;
        }
        spans(&m.declarations)
    }
}

impl Snapshot {
    /// Check all record invariants and cross-references, including optional memory.
    pub fn validate(&self) -> Check {
        require(self.version == VERSION, "unsupported snapshot version")?;
        let index = Index::new(self)?;
        index.evidence(&self.evidence)?;
        for f in &self.results {
            index.fact(f)?;
        }
        if let Some(m) = &self.memory {
            index.memory(m, self)?;
        }
        let mut outputs = HashSet::new();
        for row in &self.correspondence {
            name(&row.output)?;
            require(outputs.insert(&row.output), "duplicate output occurrence")?;
            require(!row.sources.is_empty(), "empty occurrence sources")?;
            index.sources(&row.sources)?;
        }
        Ok(())
    }

    /// Check that two validated snapshots share the entire scope and graph.
    pub fn require_compatible(&self, other: &Self) -> Check {
        require(
            self.version == VERSION && other.version == VERSION,
            "unsupported snapshot version",
        )?;
        require(self.scope == other.scope, "incompatible scopes")?;
        require(self.graph == other.graph, "incompatible graphs")
    }
}
