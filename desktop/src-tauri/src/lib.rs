use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use tauri::{Manager, RunEvent};
use uuid::Uuid;

#[derive(Clone, Serialize)]
pub struct BackendConfig {
    pub url: String,
    pub token: String,
}

#[derive(Deserialize)]
struct HandshakeLine {
    ready: bool,
    host: String,
    port: u16,
}

struct BackendState {
    config: Result<BackendConfig, String>,
    child: Mutex<Option<Child>>,
}

impl BackendState {
    fn stop(&self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}

impl Drop for BackendState {
    fn drop(&mut self) {
        self.stop();
    }
}

fn find_bundled_backend(resource_dir: Option<&Path>) -> Option<PathBuf> {
    let bin_name = if cfg!(windows) {
        "gradedesk-backend.exe"
    } else {
        "gradedesk-backend"
    };
    let mut dirs: Vec<PathBuf> = Vec::new();
    if let Some(dir) = resource_dir {
        dirs.push(dir.to_path_buf());
    }
    if let Ok(exe) = std::env::current_exe() {
        for resolved in [Some(exe.clone()), exe.canonicalize().ok()].into_iter().flatten() {
            if let Some(exe_dir) = resolved.parent() {
                dirs.push(exe_dir.to_path_buf());
                if let Some(contents_dir) = exe_dir.parent() {
                    dirs.push(contents_dir.join("Resources"));
                }
            }
        }
    }
    for dir in dirs {
        for rel in [
            Path::new("backend").join(bin_name),
            Path::new("resources").join("backend").join(bin_name),
        ] {
            let candidate = dir.join(rel);
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }
    None
}

fn candidate_project_roots() -> Vec<PathBuf> {
    let mut roots = Vec::new();
    if let Ok(explicit) = std::env::var("GRADEDESK_PROJECT_DIR") {
        roots.push(PathBuf::from(explicit));
    }
    if let Ok(exe) = std::env::current_exe() {
        for ancestor in exe.ancestors() {
            roots.push(ancestor.to_path_buf());
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        for ancestor in cwd.ancestors() {
            roots.push(ancestor.to_path_buf());
        }
    }
    #[cfg(debug_assertions)]
    {
        let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        if let Some(repo_root) = manifest_dir.parent().and_then(Path::parent) {
            roots.push(repo_root.to_path_buf());
        }
    }
    roots
}

fn find_project_root() -> Result<PathBuf, String> {
    for dir in candidate_project_roots() {
        if dir.join("server").join("main.py").is_file() {
            return Ok(dir);
        }
    }
    Err("找不到内置后端程序，也未找到 GradeDesk 源码目录（server/main.py）。".into())
}

fn find_python(project_root: &Path) -> Result<PathBuf, String> {
    if let Ok(explicit) = std::env::var("GRADEDESK_PYTHON") {
        let p = PathBuf::from(explicit);
        if p.is_file() {
            return Ok(p);
        }
    }
    let venv_candidates = if cfg!(windows) {
        vec![
            project_root.join(".venv").join("Scripts").join("python.exe"),
            project_root.join(".venv").join("bin").join("python"),
        ]
    } else {
        vec![
            project_root.join(".venv").join("bin").join("python"),
            project_root.join(".venv").join("bin").join("python3"),
        ]
    };
    for candidate in venv_candidates {
        if candidate.is_file() {
            return Ok(candidate);
        }
    }
    Err(format!(
        "在 {} 中未找到 .venv Python 虚拟环境，请先安装 Python 依赖。",
        project_root.display()
    ))
}

fn build_backend_command(resource_dir: Option<&Path>, token: &str) -> Result<Command, String> {
    let mut cmd = if let Some(bundled) = find_bundled_backend(resource_dir) {
        let mut c = Command::new(&bundled);
        if let Some(parent) = bundled.parent() {
            c.current_dir(parent);
        }
        c.args(["--host", "127.0.0.1", "--port", "0"]);
        c
    } else {
        let project_root = find_project_root()?;
        let python = find_python(&project_root)?;
        let mut c = Command::new(&python);
        c.current_dir(&project_root).args([
            "-u",
            "-m",
            "server.main",
            "--host",
            "127.0.0.1",
            "--port",
            "0",
        ]);
        c
    };

    cmd.env("PYTHONUTF8", "1")
        .env("GRADEDESK_SERVER_TOKEN", token)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }

    Ok(cmd)
}

fn spawn_backend(resource_dir: Option<&Path>) -> Result<(BackendConfig, Child), String> {
    let token = format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple());
    let mut cmd = build_backend_command(resource_dir, &token)?;

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("无法启动 GradeDesk 本地后端引擎: {e}"))?;

    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "无法读取本地后端标准输出".to_string())?;
    let stderr = child.stderr.take();

    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    let read_res = reader.read_line(&mut line);

    if read_res.is_err() || line.trim().is_empty() {
        let mut err_buf = String::new();
        if let Some(mut s) = stderr {
            use std::io::Read;
            let _ = s.read_to_string(&mut err_buf);
        }
        let _ = child.kill();
        let _ = child.wait();
        return Err(format!("本地后端未能完成启动握手：{}", err_buf.trim()));
    }

    let handshake: HandshakeLine = serde_json::from_str(line.trim()).map_err(|e| {
        let _ = child.kill();
        let _ = child.wait();
        format!("无法解析后端握手信息 ({}): {e}", line.trim())
    })?;

    if !handshake.ready || handshake.port == 0 {
        let _ = child.kill();
        let _ = child.wait();
        return Err("本地后端返回无效端口".into());
    }

    thread::spawn(move || {
        let mut sink = String::new();
        while reader.read_line(&mut sink).unwrap_or(0) > 0 {
            sink.clear();
        }
    });
    if let Some(s) = stderr {
        thread::spawn(move || {
            let mut err_reader = BufReader::new(s);
            let mut sink = String::new();
            while err_reader.read_line(&mut sink).unwrap_or(0) > 0 {
                sink.clear();
            }
        });
    }

    let url = format!("http://{}:{}", handshake.host, handshake.port);
    Ok((BackendConfig { url, token }, child))
}

#[tauri::command]
fn get_backend_config(state: tauri::State<'_, BackendState>) -> Result<BackendConfig, String> {
    state.config.clone()
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let res_dir = app.path().resource_dir().ok();
            let backend = match spawn_backend(res_dir.as_deref()) {
                Ok((config, child)) => BackendState {
                    config: Ok(config),
                    child: Mutex::new(Some(child)),
                },
                Err(err) => BackendState {
                    config: Err(err),
                    child: Mutex::new(None),
                },
            };
            app.manage(backend);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![get_backend_config])
        .build(tauri::generate_context!())
        .expect("error while building GradeDesk desktop shell");

    app.run(|app_handle, event| {
        if matches!(event, RunEvent::Exit | RunEvent::ExitRequested { .. }) {
            if let Some(state) = app_handle.try_state::<BackendState>() {
                state.stop();
            }
        }
    });
}
