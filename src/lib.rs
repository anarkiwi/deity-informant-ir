//! Architecture-independent analysis records. Use [decode] and [encode] at
//! exchange boundaries to validate the whole graph and its evidence.

mod model;
mod validate;

pub use model::*;
pub use serde_json::Error;

/// Wire version accepted by this library.
pub const VERSION: u32 = 1;

/// Decode one snapshot. Parse directly into records so repeated keys are visible.
pub fn decode(bytes: &[u8]) -> Result<Snapshot, Error> {
    let snapshot: Snapshot = serde_json::from_slice(bytes)?;
    snapshot.validate()?;
    Ok(snapshot)
}

/// Validate and emit compact UTF-8 with recursively ordered object keys.
pub fn encode(snapshot: &Snapshot) -> Result<Vec<u8>, Error> {
    snapshot.validate()?;
    let mut value = serde_json::to_value(snapshot)?;
    value.sort_all_objects();
    serde_json::to_vec(&value)
}

/// Decode the ordered effects of one instruction in its mapping and variant.
pub trait InstructionEffects {
    type Error;
    fn effects(&self, site: &Site, bytes: &[u8]) -> Result<Instruction, Self::Error>;
}

/// Execute an ordered batch using the provider's machine, images and driver.
/// Events preserve execution order and identify their originating state.
pub trait BatchExecution {
    type Error;
    fn execute(&mut self, scope: &Scope, states: &[State]) -> Result<Vec<Event>, Self::Error>;
}
