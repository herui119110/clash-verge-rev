"""Publish one complete, signed set of desktop packages to the alpha channel."""

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

CHANNEL = "updater-alpha"
VERSION = os.environ["VERSION"]
TAG = f"v{VERSION}"
REPO = os.environ["GITHUB_REPOSITORY"]


def gh(*args):
    """Stop publication if GitHub rejects an operation."""
    return subprocess.check_output(["gh", *args], text=True).strip()


def alpha_version(value):
    """Compare numeric components so alpha.10 follows alpha.9."""
    match = re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)-alpha\.([1-9]\d*)", value)
    if not match:
        raise SystemExit("Expected an alpha version such as 2.6.1-alpha.1")
    return tuple(map(int, match.groups()))


def publish(tags):
    """Verify all platforms before making the new release visible to clients."""
    config = json.loads(Path("src-tauri/tauri.conf.json").read_text())
    public_key = base64.b64decode(config["plugins"]["updater"]["pubkey"])
    Path("alpha.pub").write_bytes(public_key)
    packages = Path("packages-alpha")
    platforms = {}
    assets = []
    for platform, bundle, suffix in [
        ("windows-x86_64", "nsis", "_x64-setup.exe"),
        ("windows-aarch64", "nsis", "_arm64-setup.exe"),
        ("linux-x86_64", "deb", "_amd64.deb"),
        ("darwin-aarch64", "app", ".app.tar.gz"),
    ]:
        # Require a unique match. The macOS updater consumes the app archive, not the disk image.
        package, = packages.rglob(f"*{suffix}")
        signature = Path(f"{package}.sig").read_text().strip()
        Path("alpha.minisig").write_bytes(base64.b64decode(signature))
        subprocess.run(["minisign", "-Vm", package, "-p", "alpha.pub", "-x", "alpha.minisig"], check=True)
        file = package.rename(package.with_name(package.name.replace(" ", ".")))
        sig = Path(f"{file}.sig")
        sig.write_text(signature)
        assets.extend([file, sig])
        entry = {"url": f"https://github.com/{REPO}/releases/download/{TAG}/{file.name}", "signature": signature}
        platforms[platform] = platforms[f"{platform}-{bundle}"] = entry

    dmg, = packages.rglob("*.dmg")
    assets.append(dmg.rename(dmg.with_name(dmg.name.replace(" ", "."))))
    notes = os.environ["NOTES"]
    if TAG not in tags:
        gh("release", "create", TAG, "--target", os.environ["GITHUB_SHA"], "--prerelease",
           "--title", f"Clash Verge {TAG}", f"--notes={notes}", *assets)

    # A retry after the package upload must never advertise different bytes for the same version.
    release = json.loads(gh("api", f"repos/{REPO}/releases/tags/{TAG}"))
    digests = {asset["name"]: asset["digest"] for asset in release["assets"]}
    for file in assets:
        with file.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digests.get(file.name) != f"sha256:{digest}":
            raise SystemExit(f"Release asset mismatch: {file.name}")

    manifest = {"version": VERSION, "notes": release["body"], "pub_date": release["published_at"],
                "platforms": platforms}
    Path("update.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    if CHANNEL in tags:
        gh("release", "upload", CHANNEL, "update.json", "--clobber")
    else:
        gh("release", "create", CHANNEL, "--prerelease", "--title", "Alpha updates",
           "--notes", "Update manifest for the alpha channel.", "update.json")


if os.environ["GITHUB_REF"] != "refs/heads/dev":
    raise SystemExit("Publish alpha builds from dev")
version = alpha_version(VERSION)
tags = gh("release", "list", "--limit", "1000", "--exclude-drafts", "--json", "tagName",
          "--jq", ".[].tagName").splitlines()
for tag in tags:
    if re.fullmatch(r"v\d+\.\d+\.\d+-alpha\.\d+", tag) and alpha_version(tag[1:]) > version:
        raise SystemExit(f"A newer alpha already exists: {tag}")
if sys.argv[1] == "check":
    if TAG in tags:
        raise SystemExit(f"Choose a version higher than {TAG}")
elif sys.argv[1] == "publish":
    publish(tags)
