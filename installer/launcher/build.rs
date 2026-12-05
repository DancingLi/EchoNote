fn main() {
    let mut res = winres::WindowsResource::new();
    res.set_icon("../../assets/echonote.ico");
    res.set("ProductName", "EchoNote");
    res.set("FileDescription", "EchoNote — Local Qwen3-ASR Meeting Studio");
    res.set("CompanyName", "EchoNote Local Studio");
    res.set("LegalCopyright", "EchoNote Local Studio");
    res.set("FileVersion", "1.0.2.0");
    res.set("ProductVersion", "1.0.2.0");
    res.compile().expect("Failed to compile Windows icon/version resource");
}
