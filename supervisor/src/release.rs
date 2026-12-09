use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use anyhow::{bail, Context, Result};
use sha2::{Digest, Sha256};
use zip::ZipArchive;

pub struct ReleaseInfo {
    pub root: PathBuf,
    pub public_dir: PathBuf,
    pub bridge: PathBuf,
    pub digest: String,
    pub reused: bool,
}

impl ReleaseInfo {
    fn new(root: PathBuf, digest: String, reused: bool) -> Self {
        Self {
            public_dir: root.join("public"),
            bridge: root.join("bridge").join("web-worker.php"),
            root,
            digest,
            reused,
        }
    }
}

fn log(message: impl AsRef<str>) {
    eprintln!("[supervisor] {}", message.as_ref());
}

fn sha256_file(path: &Path) -> Result<String> {
    let mut file = File::open(path)
        .with_context(|| format!("opening app zip {}", path.display()))?;
    let mut hasher = Sha256::new();
    let mut buffer = vec![0u8; 1024 * 1024];

    loop {
        let read = file.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }

    Ok(format!("{:x}", hasher.finalize()))
}

fn unique_suffix() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0)
}

/// Extract `app.zip` into a content-addressed release directory. A completed
/// release is reused on restart, so the bundle is only unpacked once per digest.
pub fn ensure_release(releases_dir: &Path, zip_path: &Path) -> Result<ReleaseInfo> {
    if !zip_path.is_file() {
        bail!("app zip not found at {}", zip_path.display());
    }

    fs::create_dir_all(releases_dir)
        .with_context(|| format!("creating releases dir {}", releases_dir.display()))?;

    let digest = sha256_file(zip_path)?;
    let target = releases_dir.join(&digest);
    let marker = target.join(".complete");

    if marker.is_file() {
        log(format!(
            "reusing cached release {} at {} (skipped extraction)",
            short(&digest),
            target.display()
        ));
        return Ok(ReleaseInfo::new(target, digest, true));
    }

    let staging = releases_dir.join(format!(
        ".staging-{}-{}",
        std::process::id(),
        unique_suffix()
    ));

    if staging.exists() {
        let _ = fs::remove_dir_all(&staging);
    }
    fs::create_dir_all(&staging)?;

    let file = File::open(zip_path)?;
    let mut archive = ZipArchive::new(file).context("reading app zip")?;
    let mut extracted_files = 0usize;

    for index in 0..archive.len() {
        let mut entry = archive.by_index(index)?;

        let relative = match entry.enclosed_name() {
            Some(path) => path.to_path_buf(),
            None => bail!("refusing unsafe zip entry: {}", entry.name()),
        };

        if relative.as_os_str().is_empty() {
            continue;
        }

        let destination = staging.join(&relative);

        if entry.is_dir() {
            fs::create_dir_all(&destination)?;
            continue;
        }

        if let Some(parent) = destination.parent() {
            fs::create_dir_all(parent)?;
        }

        let size = entry.size();
        let mut output = File::create(&destination)
            .with_context(|| format!("creating {}", destination.display()))?;
        std::io::copy(&mut entry, &mut output)?;
        output.flush()?;

        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if let Some(mode) = entry.unix_mode() {
                let mut permissions = fs::metadata(&destination)?.permissions();
                permissions.set_mode(mode & 0o777);
                fs::set_permissions(&destination, permissions)?;
            }
        }

        extracted_files += 1;

        if extracted_files % 1000 == 0 {
            log(format!(
                "extracting: {} files ({} bytes last entry)",
                extracted_files, size
            ));
        }
    }

    for required in [
        "artisan",
        "bootstrap/app.php",
        "vendor/autoload.php",
        "bridge/web-worker.php",
    ] {
        if !staging.join(required).is_file() {
            let _ = fs::remove_dir_all(&staging);
            bail!("bundle is missing required file: {required}");
        }
    }

    let mut marker_file = File::create(staging.join(".complete"))?;
    writeln!(marker_file, "{digest}")?;
    marker_file.sync_all()?;
    drop(marker_file);

    if target.exists() {
        // Another process published the same digest while we were extracting.
        let _ = fs::remove_dir_all(&staging);
    } else {
        fs::rename(&staging, &target).context("publishing extracted release")?;
    }

    log(format!(
        "extracted release {} to {} ({} files)",
        short(&digest),
        target.display(),
        extracted_files
    ));

    Ok(ReleaseInfo::new(target, digest, false))
}

fn short(digest: &str) -> &str {
    &digest[..digest.len().min(12)]
}
