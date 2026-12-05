#![windows_subsystem = "windows"]

use std::env;
use std::ffi::OsStr;
use std::fs;
use std::os::windows::ffi::OsStrExt;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const MB_OK: u32 = 0x0000_0000;
const MB_ICONERROR: u32 = 0x0000_0010;

// Must match backend/tray.py & installer/echonote.iss
const TRAY_WINDOW_CLASS: &str = "EchoNoteTrayControlWindow";
const WM_ECHONOTE_SHOW: u32 = 0x8065; // WM_APP + 101
const WM_ECHONOTE_QUIT: u32 = 0x8066; // WM_APP + 102

#[link(name = "user32")]
extern "system" {
    fn MessageBoxW(hwnd: isize, text: *const u16, caption: *const u16, utype: u32) -> i32;
    fn FindWindowW(class_name: *const u16, window_name: *const u16) -> isize;
    fn GetWindowThreadProcessId(hwnd: isize, process_id: *mut u32) -> u32;
    fn AllowSetForegroundWindow(process_id: u32) -> i32;
    fn PostMessageW(hwnd: isize, msg: u32, wparam: usize, lparam: isize) -> i32;
}

fn to_wide(s: &str) -> Vec<u16> {
    OsStr::new(s)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect()
}

fn show_error(message: &str) {
    let title_w = to_wide("EchoNote — Startup Error");
    let msg_w = to_wide(message);
    unsafe {
        MessageBoxW(0, msg_w.as_ptr(), title_w.as_ptr(), MB_OK | MB_ICONERROR);
    }
}

/// Check if an EchoNote instance is already running (foreground or hidden in system tray).
/// If found, signals it to open/restore its window (or quit) and returns true in <5ms without spawning Python.
fn signal_existing_instance(show_window: bool, quit_app: bool) -> bool {
    let class_w = to_wide(TRAY_WINDOW_CLASS);
    unsafe {
        let hwnd = FindWindowW(class_w.as_ptr(), std::ptr::null());
        if hwnd == 0 {
            return false;
        }
        if quit_app {
            PostMessageW(hwnd, WM_ECHONOTE_QUIT, 0, 0);
            return true;
        }
        if show_window {
            let mut pid: u32 = 0;
            GetWindowThreadProcessId(hwnd, &mut pid);
            if pid != 0 {
                AllowSetForegroundWindow(pid);
            }
            PostMessageW(hwnd, WM_ECHONOTE_SHOW, 0, 0);
        }
        true
    }
}

/// Discover any generic `<drive>:\AI-Models\*\.venv` environments installed locally (no hardcoded user paths).
fn discover_ai_model_venvs() -> Vec<PathBuf> {
    let mut found = Vec::new();
    for drive in ["C:", "D:", "E:", "F:"] {
        let root = PathBuf::from(format!("{drive}\\AI-Models"));
        if let Ok(entries) = fs::read_dir(&root) {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.is_dir() {
                    let venv = path.join(".venv");
                    if venv.join("Scripts").is_dir() {
                        found.push(venv);
                    }
                }
            }
        }
    }
    found
}

fn find_python(install_dir: &Path, prefer_console: bool, ai_venvs: &[PathBuf]) -> Option<PathBuf> {
    let exe_name = if prefer_console { "python.exe" } else { "pythonw.exe" };
    let fallback_name = "python.exe";

    let mut candidates: Vec<PathBuf> = Vec::new();

    if let Ok(custom_py) = env::var("ECHONOTE_PYTHON") {
        let p = PathBuf::from(custom_py);
        if p.is_file() {
            return Some(p);
        }
    }

    candidates.push(install_dir.join(".venv").join("Scripts").join(exe_name));
    candidates.push(install_dir.join(".venv").join("Scripts").join(fallback_name));

    for venv in ai_venvs {
        candidates.push(venv.join("Scripts").join(exe_name));
        candidates.push(venv.join("Scripts").join(fallback_name));
    }

    if let Ok(local_app) = env::var("LOCALAPPDATA") {
        let py_root = PathBuf::from(local_app).join("Programs").join("Python");
        for ver in ["Python313", "Python312", "Python311", "Python310"] {
            candidates.push(py_root.join(ver).join(exe_name));
            candidates.push(py_root.join(ver).join(fallback_name));
        }
    }

    for c in candidates {
        if c.is_file() {
            return Some(c);
        }
    }

    if let Ok(path_var) = env::var("PATH") {
        for dir in env::split_paths(&path_var) {
            for name in [exe_name, fallback_name] {
                let cand = dir.join(name);
                if cand.is_file() {
                    return Some(cand);
                }
            }
        }
    }
    None
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let is_cli_mode = args.iter().any(|a| a == "--headless" || a == "--browser");
    let is_background = args.iter().any(|a| a == "--background");
    let is_quit = args.iter().any(|a| a == "--quit");

    if is_quit {
        let _ = signal_existing_instance(false, true);
        return;
    }

    // Instant single-instance wakeup before even spawning Python
    if !is_cli_mode && signal_existing_instance(!is_background, false) {
        return;
    }

    let exe_path = match env::current_exe() {
        Ok(p) => p,
        Err(e) => {
            show_error(&format!("Unable to resolve EchoNote executable path: {e}"));
            return;
        }
    };
    let install_dir = match exe_path.parent() {
        Some(p) => p.to_path_buf(),
        None => {
            show_error("Unable to resolve EchoNote installation directory.");
            return;
        }
    };

    let desktop_py = install_dir.join("desktop.py");
    if !desktop_py.is_file() {
        show_error(&format!(
            "EchoNote installation is incomplete (missing {}). Please reinstall EchoNote.",
            desktop_py.display()
        ));
        return;
    }

    let ai_venvs = discover_ai_model_venvs();

    let python = match find_python(&install_dir, is_cli_mode, &ai_venvs) {
        Some(p) => p,
        None => {
            show_error(
                "Python 3.11+ with PyTorch CUDA & qwen-asr was not found.\n\n\
                 Install Python 3.13 or set ECHONOTE_PYTHON to your pythonw.exe path.",
            );
            return;
        }
    };

    let mut py_paths: Vec<PathBuf> = vec![install_dir.clone()];
    let vendor_dir = install_dir.join("vendor");
    if vendor_dir.is_dir() {
        py_paths.push(vendor_dir);
    }
    for venv in &ai_venvs {
        let sp = venv.join("Lib").join("site-packages");
        if sp.is_dir() {
            py_paths.push(sp);
        }
    }
    if let Ok(existing) = env::var("PYTHONPATH") {
        for p in env::split_paths(&existing) {
            if !p.as_os_str().is_empty() {
                py_paths.push(p);
            }
        }
    }
    let joined_pypath = env::join_paths(&py_paths).unwrap_or_default();

    let mut cmd = Command::new(&python);
    cmd.arg(&desktop_py)
        .args(&args)
        .current_dir(&install_dir)
        .env("PYTHONUTF8", "1")
        .env("ECHONOTE_INSTALL_DIR", &install_dir)
        .env("ECHONOTE_EXE_PATH", &exe_path)
        .env("PYTHONPATH", joined_pypath)
        .creation_flags(CREATE_NO_WINDOW);

    match cmd.spawn() {
        Ok(mut child) => {
            // Keep EchoNote.exe alive until app fully quits so Taskbar pinning and Inno Setup tracking stay accurate
            let _ = child.wait();
        }
        Err(e) => {
            show_error(&format!(
                "Failed to launch EchoNote using {}:\n\n{e}",
                python.display()
            ));
        }
    }
}
