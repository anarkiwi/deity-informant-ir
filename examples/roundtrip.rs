//! Validate a snapshot on stdin and write its canonical representation.
use deity_informant_ir::{decode, encode};
use std::io::{self, Read, Write};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut bytes = Vec::new();
    io::stdin().read_to_end(&mut bytes)?;
    io::stdout().write_all(&encode(&decode(&bytes)?)?)?;
    Ok(())
}
