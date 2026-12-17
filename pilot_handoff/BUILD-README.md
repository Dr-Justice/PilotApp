# RR Pilot App build and release

Application version: `1.0` (the source version is intentionally unchanged).
Repository: https://github.com/Dr-Justice/PilotApp

## Release process

1. Push the completed source to the `main` branch.
2. Create and push a version tag, for example `v1.0`:
   `git tag v1.0 && git push origin v1.0`
3. GitHub Actions builds the Windows Inno Setup installer, an x86_64 Debian package, and an x86_64 Arch package.
4. When all three jobs succeed, the workflow publishes a GitHub Release containing the installers.
5. `rr-ops.com` can point its download buttons at the release assets or query the GitHub Releases API for the latest release.

A manual workflow run builds downloadable workflow artifacts but does not publish a release. A tag push publishes a release.

## Build details

- Windows: Python 3.12 + PyInstaller onedir + Inno Setup 6.
- Linux: Ubuntu 22.04 + Python 3.10 + PyInstaller onedir. Python packages and the Python runtime are bundled into the application directory.
- Debian package: x86_64 `.deb`, installs the bundled application under `/opt/rr-pilot-app/app`.
- Arch package: x86_64 `.pkg.tar.zst`, built in an Arch Linux container using the same Ubuntu-built Linux application bundle.
- Linux packages still depend on operating-system libraries and desktop integration tools (Tk/X11 libraries, `xdotool`, clipboard tools, and GLib). They no longer depend on distro-provided Python, gRPC, protobuf, Pillow, psutil, or pyperclip packages.

The Linux binary is built on Ubuntu 22.04 to keep its glibc baseline lower than current Ubuntu/Arch releases. This is not a guarantee for every Linux distribution; the target remains x86_64 Linux with compatible glibc and desktop libraries.

## Website distribution

The website remains the user-facing download location. Its buttons should link to the installer assets attached to the latest public GitHub Release. The website source is not part of this Pilot App repository, so its HTML/server changes are a separate deployment step.

The installer packages contain the compiled application bundle. They do not download loose source files from the `main` branch during installation; doing that would make an installed version dependent on mutable source and could mismatch its installer and application files. GitHub Releases is the immutable, versioned distribution source.

## Validation limits

GitHub Actions performs clean builds and checks that expected files are produced. Passing CI does not replace installing the packages on representative Ubuntu and Arch desktop machines and testing the app against Star Citizen telemetry and the focus-adapter integrations.
