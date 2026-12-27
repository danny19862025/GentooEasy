use std::{
    collections::{BTreeMap, BTreeSet},
    env, fs,
    path::{Path, PathBuf},
    process::{Command, Output},
};

#[derive(Clone, Debug)]
pub struct App {
    pub id: String,
    pub name: String,
    pub icon: String,
    pub executable: String,
    pub desktop: PathBuf,
    pub flatpak: Option<String>,
}
#[derive(Clone, Debug)]
pub struct Candidate {
    pub path: PathBuf,
    pub kind: &'static str,
    pub bytes: u64,
    pub incomplete: bool,
}
#[derive(Clone)]
pub struct Roots {
    pub home: PathBuf,
    pub config: PathBuf,
    pub cache: PathBuf,
    pub data: PathBuf,
}
impl Roots {
    pub fn current() -> Self {
        let home = PathBuf::from(env::var_os("HOME").expect("HOME must be set"));
        let xdg = |key: &str, fallback| {
            let key = if sandboxed() {
                format!("HOST_{key}")
            } else {
                key.into()
            };
            env::var_os(key)
                .map(PathBuf::from)
                .filter(|p| p.is_absolute())
                .unwrap_or_else(|| home.join(fallback))
        };
        Self {
            config: xdg("XDG_CONFIG_HOME", ".config"),
            cache: xdg("XDG_CACHE_HOME", ".cache"),
            data: xdg("XDG_DATA_HOME", ".local/share"),
            home,
        }
    }
    pub fn allowed(&self, path: &Path) -> bool {
        // Only immediate application folders, inside real user-owned data roots.
        let Ok(home) = self.home.canonicalize() else {
            return false;
        };
        [
            &self.config,
            &self.cache,
            &self.data,
            &self.home.join(".var/app"),
        ]
        .iter()
        .any(|root| {
            path.parent() == Some(root.as_path())
                && root.canonicalize().is_ok_and(|r| r.starts_with(&home))
                && path
                    .file_name()
                    .is_some_and(|n| safe_name(&n.to_string_lossy()))
                && fs::symlink_metadata(path).is_ok_and(|m| !m.file_type().is_symlink())
        })
    }
}
fn safe_name(s: &str) -> bool {
    !s.is_empty() && s != "." && s != ".." && !s.contains('/') && !s.contains('\\')
}
pub fn parse_desktop(text: &str, path: PathBuf) -> Option<App> {
    let mut fields = BTreeMap::new();
    let mut active = false;
    for line in text.lines().map(str::trim) {
        if line.starts_with('[') {
            active = line == "[Desktop Entry]";
            continue;
        }
        if active
            && !line.starts_with('#')
            && let Some((k, v)) = line.split_once('=')
        {
            fields.insert(k, v);
        }
    }
    if fields.get("Type") != Some(&"Application") || fields.get("Hidden") == Some(&"true") {
        return None;
    }
    let id = path.file_stem()?.to_str()?.to_owned();
    Some(App {
        id,
        name: fields.get("Name")?.to_string(),
        icon: fields
            .get("Icon")
            .unwrap_or(&"application-x-executable")
            .to_string(),
        executable: fields
            .get("Exec")
            .unwrap_or(&"")
            .split_whitespace()
            .next()
            .unwrap_or("")
            .trim_matches('"')
            .to_string(),
        desktop: path,
        flatpak: fields.get("X-Flatpak").map(|s| s.to_string()),
    })
}
pub fn discover(roots: &Roots) -> Vec<App> {
    let mut dirs = vec![
        roots.data.join("applications"),
        roots
            .home
            .join(".local/share/flatpak/exports/share/applications"),
    ];
    let system = if sandboxed() {
        host_output("printenv", &["XDG_DATA_DIRS"])
            .ok()
            .filter(|out| out.status.success())
            .map(|out| String::from_utf8_lossy(&out.stdout).trim().to_owned())
    } else {
        env::var("XDG_DATA_DIRS").ok()
    }
    .filter(|s| !s.is_empty())
    .unwrap_or_else(|| "/usr/local/share:/usr/share".into());
    dirs.extend(
        system
            .split(':')
            .filter(|s| !s.is_empty())
            .map(|s| Path::new(s).join("applications")),
    );
    dirs.push(PathBuf::from("/var/lib/flatpak/exports/share/applications"));
    dirs.push(PathBuf::from("/var/lib/snapd/desktop/applications"));
    if sandboxed() {
        dirs = dirs
            .into_iter()
            .map(|p| {
                if p.starts_with("/usr") {
                    Path::new("/run/host").join(p.strip_prefix("/").unwrap())
                } else {
                    p
                }
            })
            .collect();
    }
    let mut seen = BTreeSet::new();
    let mut apps = vec![];
    for dir in dirs {
        if let Ok(entries) = fs::read_dir(dir) {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.extension().is_none_or(|s| s != "desktop") {
                    continue;
                }
                if !seen.insert(entry.file_name()) {
                    continue;
                }
                if let Ok(text) = fs::read_to_string(&path)
                    && let Some(app) = parse_desktop(&text, path)
                {
                    apps.push(app);
                }
            }
        }
    }
    apps.sort_by_key(|a| a.name.to_lowercase());
    apps
}
fn measure(path: &Path) -> (u64, bool) {
    let mut stack = vec![path.to_path_buf()];
    let mut bytes: u64 = 0;
    let mut incomplete = false;
    let mut count = 0;
    while let Some(p) = stack.pop() {
        count += 1;
        if count > 200_000 {
            incomplete = true;
            break;
        }
        match fs::symlink_metadata(&p) {
            Ok(m) if m.is_dir() => match fs::read_dir(p) {
                Ok(entries) => {
                    for e in entries {
                        match e {
                            Ok(e) => stack.push(e.path()),
                            Err(_) => incomplete = true,
                        }
                    }
                }
                Err(_) => incomplete = true,
            },
            Ok(m) => bytes = bytes.saturating_add(m.len()),
            Err(_) => incomplete = true,
        }
    }
    (bytes, incomplete)
}
pub fn candidates(app: &App, roots: &Roots) -> Vec<Candidate> {
    let mut names = BTreeSet::new();
    for s in [&app.id, &app.name] {
        if safe_name(s) {
            names.insert(s.clone());
            names.insert(s.to_lowercase());
        }
    }
    if let Some(s) = &app.flatpak
        && safe_name(s)
    {
        names.insert(s.clone());
    }
    // Exec is supporting evidence only: generic wrappers must never become cleanup targets.
    let mut result = vec![];
    for (root, kind) in [
        (&roots.config, "Settings"),
        (&roots.cache, "Cache"),
        (&roots.data, "Application data"),
    ] {
        for name in &names {
            let path = root.join(name);
            if roots.allowed(&path) {
                let (bytes, incomplete) = measure(&path);
                result.push(Candidate {
                    path,
                    kind,
                    bytes,
                    incomplete,
                });
            }
        }
    }
    if let Some(id) = &app.flatpak {
        let path = roots.home.join(".var/app").join(id);
        if roots.allowed(&path) {
            let (bytes, incomplete) = measure(&path);
            result.push(Candidate {
                path,
                kind: "Flatpak sandbox",
                bytes,
                incomplete,
            });
        }
    }
    result.sort_by(|a, b| a.path.cmp(&b.path));
    result.dedup_by(|a, b| a.path == b.path);
    result
}
pub fn size(bytes: u64) -> String {
    let mut n = bytes as f64;
    let mut unit = "B";
    for u in ["KiB", "MiB", "GiB", "TiB"] {
        if n < 1024.0 {
            break;
        }
        n /= 1024.0;
        unit = u;
    }
    format!("{n:.1} {unit}")
}
fn quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', "'\\''"))
}
pub fn trash_path(path: &Path) -> Result<(), String> {
    if sandboxed() {
        // Directory trashing is not supported reliably by desktop portals.
        // Use the host's GIO utility so restoration works in its file manager.
        let path = path.to_str().ok_or("The folder path is not valid UTF-8")?;
        let output = host_output("gio", &["trash", "--", path])
            .map_err(|e| format!("Could not run the host Trash tool: {e}"))?;
        if output.status.success() {
            Ok(())
        } else {
            Err(format!(
                "Host Trash failed: {}. Ensure gio is installed (dev-libs/glib).",
                String::from_utf8_lossy(&output.stderr).trim()
            ))
        }
    } else {
        use gtk::gio::prelude::*;
        gtk::gio::File::for_path(path)
            .trash(gtk::gio::Cancellable::NONE)
            .map_err(|e| e.to_string())
    }
}
fn sandboxed() -> bool {
    Path::new("/.flatpak-info").exists()
}
fn host_output(tool: &str, args: &[&str]) -> std::io::Result<Output> {
    if sandboxed() {
        Command::new("flatpak-spawn")
            .args(["--host", tool])
            .args(args)
            .output()
    } else {
        Command::new(tool).args(args).output()
    }
}
/// `category/name-1.2-r3` without its version.
fn package_name(category: &str, folder: &str) -> Option<String> {
    let base = match folder.rsplit_once("-r") {
        Some((base, revision)) if revision.bytes().all(|c| c.is_ascii_digit()) => base,
        _ => folder,
    };
    let (name, version) = base.rsplit_once('-')?;
    let package = format!("{category}/{name}");
    (version.starts_with(|c: char| c.is_ascii_digit()) && crate::valid_id(&package))
        .then_some(package)
}
/// Find the one installed package that owns `target`, from Portage's own file lists.
fn package_owner(database: &Path, target: &Path) -> Option<String> {
    let target = target.to_str().filter(|path| !path.contains('\n'))?;
    let wanted = [format!("obj {target} "), format!("sym {target} -> ")];
    let mut owners = std::collections::BTreeSet::new();
    for category in fs::read_dir(database).ok()?.flatten() {
        for package in fs::read_dir(category.path())
            .into_iter()
            .flatten()
            .flatten()
        {
            let Ok(contents) = fs::read(package.path().join("CONTENTS")) else {
                continue;
            };
            let contents = String::from_utf8_lossy(&contents);
            if contents
                .lines()
                .any(|line| wanted.iter().any(|start| line.starts_with(start)))
            {
                owners.insert(package_name(
                    &category.file_name().to_string_lossy(),
                    &package.file_name().to_string_lossy(),
                )?);
            }
        }
    }
    // Do not guess between several owners.
    (owners.len() == 1).then(|| owners.pop_first())?
}
pub fn uninstall_hint(app: &App) -> String {
    if let Some(id) = &app.flatpak {
        return format!("flatpak uninstall {}", quote(id));
    }
    // Prefer ownership of the launcher over Exec, which may name a generic wrapper.
    let desktop = app
        .desktop
        .strip_prefix("/run/host")
        .unwrap_or(&app.desktop)
        .to_path_buf();
    let mut targets = vec![desktop];
    if app.executable.starts_with('/') {
        targets.push(PathBuf::from(&app.executable));
    } else if !app.executable.is_empty()
        && let Ok(out) = host_output(
            "sh",
            &["-c", "command -v \"$1\"", "appcleaner", &app.executable],
        )
        && out.status.success()
    {
        let path = String::from_utf8_lossy(&out.stdout).trim().to_owned();
        if path.starts_with('/') {
            targets.push(PathBuf::from(path));
        }
    }
    for target in targets {
        if let Some(package) = package_owner(Path::new("/var/db/pkg"), &target) {
            return format!("sudo emerge --ask --depclean {}", quote(&package));
        }
    }
    "No supported package owner found. Use your software center or the original installer (including Snap, AppImage, Nix, and immutable system apps).".into()
}
/// Run only generated, supported uninstall commands. Package data is passed as argv, never evaluated.
pub fn uninstall_terminal_args(hint: &str) -> Result<Vec<String>, String> {
    let parsed = gtk::glib::shell_parse_argv(hint).map_err(|e| e.to_string())?;
    let args: Vec<String> = parsed
        .iter()
        .map(|s| s.to_string_lossy().into_owned())
        .collect();
    let prefixes: &[&[&str]] = &[
        &["flatpak", "uninstall"],
        &["sudo", "emerge", "--ask", "--depclean"],
    ];
    if !prefixes.iter().any(|prefix| {
        args.len() == prefix.len() + 1 && prefix.iter().zip(&args).all(|(a, b)| *a == b)
    }) {
        return Err("No supported uninstall command is available for this application.".into());
    }
    let package = args.last().ok_or("Missing package name")?;
    if package.is_empty()
        || package.starts_with('-')
        || !package
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"+-._:/".contains(&c))
    {
        return Err("Invalid package identifier; nothing was run.".into());
    }
    let mut terminal = vec![
        "/usr/bin/bash".into(),
        "-c".into(),
        include_str!("../../scripts/cleaner-uninstall.sh").into(),
        "gentooeasy-cleaner-uninstall".into(),
    ];
    terminal.extend(args);
    Ok(terminal)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn owner_comes_from_portage_file_lists() {
        for (folder, name) in [
            ("tool-2-gui-1.4-r1", Some("a/tool-2-gui")),
            ("font-adobe-100dpi-1.0.4", Some("a/font-adobe-100dpi")),
            ("gtk+-3.24.50", Some("a/gtk+")),
            ("no-version", None),
            ("bad;id-1", None),
        ] {
            assert_eq!(package_name("a", folder).as_deref(), name, "{folder}");
        }
        let root = env::temp_dir().join(format!("gentooeasy-owner-{}", std::process::id()));
        for (package, contents) in [
            (
                "a/one-1",
                "dir /usr\nobj /usr/bin/one d41d8 1\nsym /usr/bin/uno -> one 1\nobj /usr/share/both x 1\n",
            ),
            (
                "b/two-2-r1",
                "obj /usr/bin/one-more d41d8 1\nobj /usr/share/both x 1\n",
            ),
        ] {
            fs::create_dir_all(root.join(package)).unwrap();
            fs::write(root.join(package).join("CONTENTS"), contents).unwrap();
        }
        let owner = |path: &str| package_owner(&root, Path::new(path));
        assert_eq!(owner("/usr/bin/one").as_deref(), Some("a/one"));
        assert_eq!(owner("/usr/bin/uno").as_deref(), Some("a/one"));
        assert_eq!(owner("/usr/share/both"), None);
        assert_eq!(owner("/usr/bin/missing"), None);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn parses_only_main_section() {
        let app = parse_desktop("[Desktop Entry]\nType=Application\nName=Example\nExec=example %U\n[Desktop Action Other]\nName=Wrong",PathBuf::from("example.desktop")).unwrap();
        assert_eq!(app.name, "Example");
        assert_eq!(app.executable, "example");
    }
    #[test]
    fn hidden_is_not_listed() {
        assert!(
            parse_desktop(
                "[Desktop Entry]\nType=Application\nName=Hidden\nHidden=true",
                PathBuf::from("hidden.desktop")
            )
            .is_none()
        );
    }
    #[test]
    fn rejects_traversal() {
        for s in ["", ".", "..", "../oops", "/tmp"] {
            assert!(!safe_name(s));
        }
    }
    #[test]
    fn scan_does_not_follow_links_or_match_prefixes() {
        let home = env::temp_dir().join(format!("appcleaner-test-{}", std::process::id()));
        fs::create_dir_all(home.join("config/Example")).unwrap();
        fs::create_dir_all(home.join("config/Example-other")).unwrap();
        fs::write(home.join("config/Example/file"), b"hello").unwrap();
        let roots = Roots {
            home: home.clone(),
            config: home.join("config"),
            cache: home.join("cache"),
            data: home.join("data"),
        };
        let app = parse_desktop(
            "[Desktop Entry]\nType=Application\nName=Example",
            PathBuf::from("example.desktop"),
        )
        .unwrap();
        let c = candidates(&app, &roots);
        assert_eq!(c.len(), 1);
        assert_eq!(c[0].bytes, 5);
        std::os::unix::fs::symlink("/tmp", home.join("config/example")).unwrap();
        assert_eq!(candidates(&app, &roots).len(), 1);
        assert!(!roots.allowed(&home.join("config")));
        fs::remove_dir_all(home).unwrap();
    }
    #[test]
    fn terminal_uninstall_rejects_shell_commands_and_keeps_package_as_an_argument() {
        let args =
            uninstall_terminal_args("sudo emerge --ask --depclean 'app-misc/example'").unwrap();
        assert_eq!(
            &args[4..],
            ["sudo", "emerge", "--ask", "--depclean", "app-misc/example"]
        );
        for hint in [
            "No supported package owner found.",
            "sudo emerge --ask --depclean --ask=n",
            "flatpak uninstall 'app; touch /tmp/should-not-run'",
            "flatpak uninstall org.example.App && echo injected",
            "sh -c echo",
            "sudo emerge --ask --depclean '$(touch /tmp/should-not-run)'",
        ] {
            assert!(uninstall_terminal_args(hint).is_err(), "{hint}");
        }
    }
    #[test]
    fn terminal_uninstall_shows_the_command_and_preserves_failure_status() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!(
            "gentooeasy-uninstall-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&dir).unwrap();
        let executable = dir.join("flatpak");
        fs::write(
            &executable,
            "#!/usr/bin/bash\nprintf '%s\\n' \"$@\" > \"$TRACE\"\nexit 7\n",
        )
        .unwrap();
        fs::set_permissions(&executable, fs::Permissions::from_mode(0o700)).unwrap();
        let args = uninstall_terminal_args("flatpak uninstall 'org.example.Fixture'").unwrap();
        let out = Command::new(&args[0])
            .args(&args[1..])
            .env("PATH", &dir)
            .env("TRACE", dir.join("trace"))
            .stdin(std::process::Stdio::null())
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(7));
        assert_eq!(
            fs::read_to_string(dir.join("trace")).unwrap(),
            "uninstall\norg.example.Fixture\n"
        );
        let text = String::from_utf8_lossy(&out.stdout);
        assert!(text.contains("Command: flatpak uninstall org.example.Fixture"));
        assert!(text.contains("exit 7"));
        fs::remove_dir_all(dir).unwrap();
    }
}
