mod contract;

fn main() {
    let root = std::path::Path::new("../..");
    for (name, inputs) in [("READ", contract::READ), ("STATUS", contract::STATUS)] {
        for path in contract::paths(inputs) {
            println!("cargo:rerun-if-changed=../../{path}");
        }
        let digest =
            contract::fingerprint(root, inputs, false).expect("cannot read helper sources");
        println!("cargo:rustc-env=KIRX_{name}_BUILD={digest}");
        let shipped =
            contract::fingerprint(root, inputs, true).expect("cannot read package inputs");
        println!("cargo:rustc-env=KIRX_{name}_SHIPPED={shipped}");
    }
}
