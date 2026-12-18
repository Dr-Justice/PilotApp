# GitHub release distribution setup

Repository: `Dr-Justice/PilotApp`

## Build and publish

The workflow is `.github/workflows/release.yml`.

- Push source changes to `main`.
- Push a tag such as `v1.0` to trigger all three builds and publish a GitHub Release.
- A manual Actions run creates downloadable build artifacts for inspection but does not publish a release.

The release contains:

- `RR-Pilot-App-Setup-1.0.exe`
- `rr-pilot-app_1.0_amd64.deb`
- `rr-pilot-app-1.0-1-x86_64.pkg.tar.zst`

## Website download URLs

For a public repository, the stable latest-release links can be used directly by the website:

- Windows: `https://github.com/Dr-Justice/PilotApp/releases/latest/download/RR-Pilot-App-Setup-1.0.exe`
- Debian/Ubuntu: `https://github.com/Dr-Justice/PilotApp/releases/latest/download/rr-pilot-app_1.0_amd64.deb`
- Arch: use the version-specific asset URL shown on the latest release page, or have the website query `https://api.github.com/repos/Dr-Justice/PilotApp/releases/latest` and select the asset whose name ends in `.pkg.tar.zst`.

The fixed filenames above are suitable while the app remains at version 1.0. When the version changes, the website should resolve the matching asset names from the latest-release API rather than hardcoding the version.

## Repository visibility

GitHub's direct release download URLs are suitable for unauthenticated members only if the repository and its releases are public. If source code must remain private, do not put a personal access token in the website HTML or in the Pilot App. Use a separate public releases-only repository or have your server securely proxy authenticated GitHub asset downloads.

## Installer payload model

Each installer contains the matching compiled application bundle. The website downloads the installer from GitHub Releases; the installer installs the bundled files locally. It does not fetch mutable source files from the `main` branch during installation. This keeps the installer and installed app on the same tested release version.
