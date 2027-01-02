use deity_informant_ir::{decode, encode, Domain, Horizon, Op, Opcode, Snapshot};
use serde_json::{json, Value};

const FIXTURE: &[u8] = include_bytes!("fixture.json");

fn fixture() -> Snapshot {
    decode(FIXTURE).unwrap()
}

#[test]
fn canonical_encoding_preserves_order_and_fills_nullable_fields() {
    let mut input: Value = serde_json::from_slice(FIXTURE).unwrap();
    input.as_object_mut().unwrap().remove("memory");
    input["graph"]["edges"][0]
        .as_object_mut()
        .unwrap()
        .remove("reason");
    input["evidence"].as_array_mut().unwrap().reverse();
    let snapshot = decode(&serde_json::to_vec(&input).unwrap()).unwrap();
    let wire = encode(&snapshot).unwrap();
    assert_eq!(decode(&wire).unwrap(), snapshot);
    let text = std::str::from_utf8(&wire).unwrap();
    assert!(text.starts_with(r#"{"correspondence":[{"output":"out0","sources":[{"operation":1,"ordinal":0,"site":{"mapping":"flat""#));
    assert!(text.contains(r#""reason":null"#) && text.contains(r#""memory":null"#));
    assert!(text.contains('β') && text.ends_with(r#""version":1}"#));
}

#[test]
fn object_keys_are_unique_even_in_tagged_alternatives() {
    let wire = String::from_utf8(encode(&fixture()).unwrap()).unwrap();
    for (field, replacement) in [
        (r#""version":1"#, r#""version":1,"vers\u0069on":1"#),
        (r#""kind":"finite""#, r#""kind":"finite","kind":"finite""#),
        (r#""calls":[2,3]"#, r#""calls":[2,3],"calls":[2,3]"#),
        (r#""events":[]"#, r#""events":[],"events":[]"#),
        (r#""kind":"exact""#, r#""kind":"exact","extra":false"#),
        (r#""width":1"#, r#""width":1,"extra":null"#),
        (
            r#""kind":"observation""#,
            r#""kind":"observation","k\u0069nd":"observation""#,
        ),
        (r#""values":[0,1,255]"#, r#""values":[],"values":[0,1,255]"#),
    ] {
        let text = wire.replacen(field, replacement, 1);
        assert!(decode(text.as_bytes()).is_err(), "{replacement}");
    }
}

#[test]
fn wire_types_and_references_are_strict() {
    let input: Value = serde_json::from_slice(FIXTURE).unwrap();
    for (pointer, invalid) in [
        ("/version", json!(2)),
        ("/version", json!(1.0)),
        ("/scope/cpu", json!("")),
        ("/scope/image", json!("A".repeat(64))),
        ("/scope/states/0/label", json!("β")),
        ("/scope/horizon", json!(["finite", [2, 3]])),
        ("/scope/horizon/calls", json!([2])),
        ("/scope/entries/0/pc", json!(["code", 256])),
        ("/scope/entries/0/assumptions/0/values", json!([1, 1])),
        ("/scope/sensitive/0/offset", json!(-1)),
        ("/graph/instructions/0/bytes/0/length", json!(0)),
        (
            "/graph/instructions/0/operations/0/opcode",
            json!({"LOAD":null}),
        ),
        (
            "/graph/instructions/0/operations/1/inputs/0/width",
            json!(65536),
        ),
        ("/graph/instructions/0/accesses/0/operation", json!(2)),
        ("/graph/instructions/0/accesses/0/modulus", json!(0)),
        ("/graph/instructions/0/accesses/0/direction", json!("input")),
        ("/graph/edges/0/reason", json!("also a target")),
        ("/graph/edges/0/target/variant", json!(1)),
        ("/evidence/0/events/0/value", json!(false)),
        ("/evidence/0/events/0/access/ordinal", json!(1)),
        ("/evidence/2/state", json!("absent")),
        ("/evidence/3/certificate", json!("f".repeat(64))),
        ("/results/0/value", json!(["exact", [0, 1, 255]])),
        ("/results/0/value/values", json!([1, 0])),
        ("/results/0/access/operation", json!(3)),
        ("/memory/revision", json!("f".repeat(64))),
        ("/memory/states/0/values/0/value", json!(256)),
        ("/memory/writes/0/operation", json!(0)),
        ("/correspondence/0/sources", json!([])),
        ("/correspondence/0/sources/0/site/mapping", json!("other")),
    ] {
        let mut bad = input.clone();
        *bad.pointer_mut(pointer).unwrap() = invalid;
        assert!(
            decode(&serde_json::to_vec(&bad).unwrap()).is_err(),
            "{pointer}"
        );
    }
}

#[test]
fn domains_keep_empty_sets_distinct_and_tuples_correlated() {
    let mut s = fixture();
    s.scope.horizon = Horizon::Closure {
        proof: "a".repeat(64),
    };
    for domain in [
        Domain::Exact { values: vec![] },
        Domain::Unknown {
            reason: "unbounded".into(),
        },
        Domain::Refused {
            reason: "out of scope".into(),
        },
        Domain::Bounds {
            low: 0,
            high: u64::MAX,
        },
        Domain::Alternatives {
            rows: vec![vec![0, 5], vec![2, 1]],
        },
    ] {
        s.results[0].value = domain;
        assert_eq!(decode(&encode(&s).unwrap()).unwrap(), s);
    }
    for rows in [
        vec![],
        vec![vec![]],
        vec![vec![1], vec![1, 2]],
        vec![vec![1], vec![1]],
        vec![vec![2], vec![1]],
    ] {
        s.results[0].value = Domain::Alternatives { rows };
        assert!(encode(&s).is_err());
    }
    s.results[0].value = Domain::Bounds { low: 1, high: 0 };
    assert!(encode(&s).is_err());
}

#[test]
fn identity_includes_mapping_and_variant_and_resolves_nested_sites() {
    let mut s = fixture();
    let mut other = s.graph.instructions[0].clone();
    s.graph.instructions.push(other.clone());
    assert!(s.validate().is_err());
    other.site.variant = 1;
    s.graph.instructions[1] = other.clone();
    s.graph.edges[0].context.push(other.site.clone());
    s.memory
        .as_mut()
        .unwrap()
        .copies
        .push(vec![other.site.clone()]);
    s.validate().unwrap();
    s.graph.instructions[1].site.mapping.push('2');
    assert!(s.validate().is_err());
    s.graph.edges[0].context.clear();
    assert!(s.validate().is_err());
}

#[test]
fn discarded_load_accepts_a_predicate_and_spans_include_the_last_byte() {
    let mut s = fixture();
    let op = &mut s.graph.instructions[0].operations[0];
    op.inputs.push(op.inputs[0].clone());
    assert!(encode(&s).is_err());
    s.graph.instructions[0].operations[0].output = None;
    s.scope.volatile[0].start.offset = u64::MAX;
    assert_eq!(decode(&encode(&s).unwrap()).unwrap(), s);
    s.scope.volatile[0].length = 2;
    assert!(encode(&s).is_err());
}

#[test]
fn compatibility_compares_scope_and_graph_beyond_revision() {
    let a = fixture();
    let mut b = a.clone();
    b.results.clear();
    a.require_compatible(&b).unwrap();
    b.scope.driver.push('2');
    assert!(a.require_compatible(&b).is_err());
    b.scope = a.scope.clone();
    b.graph.edges[0].ordinal += 1;
    assert!(a.require_compatible(&b).is_err());
}

#[test]
fn a_skip_continues_at_a_later_operation_of_its_instruction() {
    let mut s = fixture();
    let flag = s.graph.instructions[0].operations[1].inputs[1].clone();
    let op = |opcode, inputs: usize, aux| Op {
        opcode,
        inputs: vec![flag.clone(); inputs],
        output: None,
        aux,
    };
    let ops = &mut s.graph.instructions[0].operations;
    ops.push(op(Opcode::Skip, 1, Some(1)));
    ops.push(op(Opcode::Repeat, 1, None));
    ops.push(op(Opcode::CallInd, 2, None));
    assert_eq!(decode(&encode(&s).unwrap()).unwrap(), s);
    for (aux, inputs) in [(None, 1), (Some(0), 1), (Some(2), 1), (Some(1), 2)] {
        let mut bad = s.clone();
        bad.graph.instructions[0].operations[2] = op(Opcode::Skip, inputs, aux);
        assert!(encode(&bad).is_err(), "{aux:?} {inputs}");
    }
    for (at, inputs) in [(3, 2), (4, 1)] {
        let mut bad = s.clone();
        bad.graph.instructions[0].operations[at].inputs = vec![flag.clone(); inputs];
        assert!(encode(&bad).is_err(), "{at}");
        bad = s.clone();
        bad.graph.instructions[0].operations[at].output = Some(flag.clone());
        assert!(encode(&bad).is_err(), "{at}");
    }
}
