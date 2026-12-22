#!/usr/bin/env bash
set -euo pipefail

REPOSITORY="Dr-Justice/PilotApp"
BASE_URL="https://github.com/${REPOSITORY}/releases/latest/download"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

if ! command -v curl >/dev/null 2>&1; then
  echo "curl is required. Please install curl and try again." >&2
  exit 1
fi

echo "Retrieving the latest RR Pilot App release..."
curl -fsSL "${BASE_URL}/SHA256SUMS" -o "${TMP_DIR}/SHA256SUMS"

if command -v apt-get >/dev/null 2>&1; then
  PACKAGE="rr-pilot-app.deb"
  curl -fL "${BASE_URL}/${PACKAGE}" -o "${TMP_DIR}/${PACKAGE}"
  EXPECTED="$(awk '$2 == "rr-pilot-app.deb" {print $1}' "${TMP_DIR}/SHA256SUMS")"
  ACTUAL="$(sha256sum "${TMP_DIR}/${PACKAGE}" | awk '{print $1}')"
  if [[ -z "${EXPECTED}" || "${ACTUAL}" != "${EXPECTED}" ]]; then
    echo "The Debian package failed its SHA-256 integrity check." >&2
    exit 1
  fi
  if [[ "$(id -u)" -eq 0 ]]; then
    apt-get install -y "${TMP_DIR}/${PACKAGE}"
  else
    sudo apt-get install -y "${TMP_DIR}/${PACKAGE}"
  fi
elif command -v pacman >/dev/null 2>&1; then
  PACKAGE="rr-pilot-app.pkg.tar.zst"
  curl -fL "${BASE_URL}/${PACKAGE}" -o "${TMP_DIR}/${PACKAGE}"
  EXPECTED="$(awk '$2 == "rr-pilot-app.pkg.tar.zst" {print $1}' "${TMP_DIR}/SHA256SUMS")"
  ACTUAL="$(sha256sum "${TMP_DIR}/${PACKAGE}" | awk '{print $1}')"
  if [[ -z "${EXPECTED}" || "${ACTUAL}" != "${EXPECTED}" ]]; then
    echo "The Arch package failed its SHA-256 integrity check." >&2
    exit 1
  fi
  if [[ "$(id -u)" -eq 0 ]]; then
    pacman -U --noconfirm "${TMP_DIR}/${PACKAGE}"
  else
    sudo pacman -U --noconfirm "${TMP_DIR}/${PACKAGE}"
  fi
else
  echo "This installer supports Debian/Ubuntu and Arch Linux package systems." >&2
  exit 1
fi

echo "RR Pilot App installation/update completed."
