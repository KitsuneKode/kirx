//! Conformance driver only. No production command publishes these snapshots.
fn main() -> std::io::Result<()> {
    let root = kirx_state::directory().expect("private test directory");
    kirx_state::replace(
        &root.join("fixture.json"),
        &std::io::read_to_string(std::io::stdin())?.into_bytes(),
    )
}
