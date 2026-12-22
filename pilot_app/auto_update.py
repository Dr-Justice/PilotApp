"""GitHub release updater for RR Pilot App.

The updater never modifies user configuration or diagnostic logs. Windows uses
the signed/HTTPS-downloaded Inno Setup package; Linux uses the native package
manager through pkexec so package ownership remains correct.
"""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from urllib.request import Request, urlopen

import tkinter.messagebox as messagebox

logger = logging.getLogger("pilot_app.updater")

REPOSITORY = "Dr-Justice/PilotApp"
LATEST_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
LATEST_DOWNLOAD = f"https://github.com/{REPOSITORY}/releases/latest/download"
REQUEST_TIMEOUT = 20
DOWNLOAD_TIMEOUT = 180


def _version_tuple(value: str) -> tuple[int, ...]:
    """Parse numeric release versions, accepting an optional leading v."""
    match = re.match(r"^\s*v?(\d+(?:\.\d+){0,3})", str(value), re.IGNORECASE)
    if not match:
        raise ValueError(f"Unsupported release version: {value!r}")
    parts = [int(part) for part in match.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def _request(url: str, timeout: int = REQUEST_TIMEOUT) -> bytes:
    req = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "RR-Pilot-App-Updater",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(req, timeout=timeout) as response:
        return response.read()


def _latest_release() -> dict:
    import json
    data = json.loads(_request(LATEST_API).decode("utf-8"))
    if data.get("draft") or data.get("prerelease"):
        raise RuntimeError("GitHub did not return a stable published release.")
    tag = data.get("tag_name")
    if not tag:
        raise RuntimeError("The latest GitHub release has no tag.")
    return data


def _asset_name() -> str:
    if os.name == "nt":
        return "RR-Pilot-App-Setup.exe"
    if sys.platform.startswith("linux"):
        if shutil.which("dpkg-query") and Path("/var/lib/dpkg/status").exists():
            return "rr-pilot-app.deb"
        if shutil.which("pacman"):
            return "rr-pilot-app.pkg.tar.zst"
        raise RuntimeError(
            "Automatic updates are not configured for this Linux package manager."
        )
    raise RuntimeError("Automatic updates are not supported on this operating system.")


def _release_asset(release: dict, filename: str) -> dict:
    for asset in release.get("assets", []):
        if asset.get("name") == filename:
            return asset
    raise RuntimeError(f"The latest release is missing {filename}.")


def _sha256_for(filename: str) -> str:
    checksum_text = _request(f"{LATEST_DOWNLOAD}/SHA256SUMS", timeout=REQUEST_TIMEOUT).decode("utf-8")
    for line in checksum_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == filename:
            digest = parts[0].lower()
            if re.fullmatch(r"[0-9a-f]{64}", digest):
                return digest
    raise RuntimeError(f"No valid SHA-256 checksum was published for {filename}.")


def _download_verified(filename: str, destination: Path) -> None:
    expected = _sha256_for(filename)
    url = f"{LATEST_DOWNLOAD}/{filename}"
    req = Request(url, headers={"User-Agent": "RR-Pilot-App-Updater"})
    digest = hashlib.sha256()
    with urlopen(req, timeout=DOWNLOAD_TIMEOUT) as response, destination.open("wb") as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            output.write(chunk)
            digest.update(chunk)
    actual = digest.hexdigest()
    if actual != expected:
        try:
            destination.unlink()
        except OSError:
            pass
        raise RuntimeError("The downloaded update failed its SHA-256 integrity check.")


def _start_windows_installer(installer: Path, app_dir: Path, app_pid: int) -> None:
    app_exe = app_dir / "PilotApp.exe"
    if not app_exe.is_file():
        raise RuntimeError("Could not locate the installed PilotApp.exe.")
    # A detached PowerShell process waits for the current app to exit, runs the
    # Inno Setup upgrade silently, then starts the updated application.
    def ps_literal(value: Path) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    ps = (
        "$ErrorActionPreference='Stop'; "
        f"$installer={ps_literal(installer)}; "
        f"$app={ps_literal(app_exe)}; "
        f"$appDir={ps_literal(app_dir)}; "
        f"$appPid={int(app_pid)}; "
        "Wait-Process -Id $appPid -Timeout 90 -ErrorAction SilentlyContinue; "
        "$installerArgs = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /DIR=\"' + $appDir + '\"'; "
        "$p=Start-Process -FilePath $installer "
        "-ArgumentList $installerArgs "
        "-Wait -PassThru; "
        "if ($p.ExitCode -eq 0) { Start-Process -FilePath $app } "
        "else { Start-Process -FilePath $app }; "
        "Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue"
    )
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-Command", ps],
        close_fds=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _start_linux_package_update(package: Path, app_pid: int) -> None:
    if not shutil.which("pkexec"):
        raise RuntimeError("pkexec is required for an authorized Linux package update.")
    package_arg = shlex.quote(str(package))
    cleanup_arg = shlex.quote(str(package.parent))
    if package.name.endswith(".deb"):
        command = (
            f"for i in $(seq 1 180); do kill -0 {int(app_pid)} 2>/dev/null || break; sleep 0.5; done; "
            f"if pkexec apt-get install -y {package_arg}; then "
            f"  /usr/bin/pilot-app >/dev/null 2>&1 & "
            f"else /usr/bin/pilot-app >/dev/null 2>&1 & fi; "
            f"rm -rf {cleanup_arg}"
        )
    elif package.name.endswith(".pkg.tar.zst"):
        command = (
            f"for i in $(seq 1 180); do kill -0 {int(app_pid)} 2>/dev/null || break; sleep 0.5; done; "
            f"if pkexec pacman -U --noconfirm {package_arg}; then "
            f"  /usr/bin/pilot-app >/dev/null 2>&1 & "
            f"else /usr/bin/pilot-app >/dev/null 2>&1 & fi; "
            f"rm -rf {cleanup_arg}"
        )
    else:
        raise RuntimeError("Unsupported Linux update package.")
    subprocess.Popen(
        ["/bin/sh", "-c", command],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )


def _download_and_apply(root, app_dir: Path, filename: str, close_callback=None) -> None:
    try:
        temp_dir = Path(tempfile.mkdtemp(prefix="rr-pilot-update-"))
        package = temp_dir / filename
        _download_verified(filename, package)
        app_pid = os.getpid()
        if os.name == "nt":
            _start_windows_installer(package, app_dir, app_pid)
        elif sys.platform.startswith("linux"):
            _start_linux_package_update(package, app_pid)
        else:
            raise RuntimeError("Unsupported operating system.")
        if close_callback is not None:
            root.after(0, close_callback)
        else:
            root.after(0, root.destroy)
    except Exception as exc:
        logger.exception("Pilot App update failed")
        error_text = str(exc)
        try:
            root.after(0, lambda error_text=error_text: messagebox.showerror(
                "Update failed",
                f"The Pilot App could not be updated.\n\n{error_text}\n\nThe current installation has not intentionally been removed.",
                parent=root,
            ))
        except Exception:
            pass


def check_for_updates(
    root,
    current_version: str,
    app_dir: Path,
    frozen: bool = True,
    close_callback=None,
) -> None:
    """Check GitHub after startup and ask before downloading/applying an update."""
    if not frozen:
        return

    def worker():
        try:
            release = _latest_release()
            latest_tag = str(release["tag_name"])
            if _version_tuple(latest_tag) <= _version_tuple(current_version):
                return
            filename = _asset_name()
            _release_asset(release, filename)
            latest_display = latest_tag.lstrip("vV")

            def ask_user():
                try:
                    accepted = messagebox.askyesno(
                        "Pilot App Update Available",
                        f"A newer version of RR Pilot App is available.\n\n"
                        f"Installed version: {current_version}\n"
                        f"Latest version: {latest_display}\n\n"
                        "Would you like to download and install the update now?",
                        parent=root,
                    )
                    if accepted:
                        messagebox.showinfo(
                            "Pilot App Update",
                            "The update is downloading. The Pilot App will close and restart when installation is ready.",
                            parent=root,
                        )
                        threading.Thread(
                            target=_download_and_apply,
                            args=(root, app_dir, filename, close_callback),
                            daemon=True,
                        ).start()
                except Exception:
                    logger.exception("Could not display update prompt")

            root.after(0, ask_user)
        except Exception as exc:
            # Update checks are best-effort: network/API failures must not block
            # the Pilot App from starting.
            logger.info("Update check skipped: %s", exc)

    threading.Thread(target=worker, name="pilot-update-check", daemon=True).start()
