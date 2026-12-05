import os
import platform
import subprocess
import sys
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

PLATFORM_TAGS = {
    "windows-amd64": "win_amd64",
    "linux-amd64": "manylinux_2_17_x86_64.manylinux2014_x86_64",
    "linux-arm64": "manylinux_2_17_aarch64.manylinux2014_aarch64",
    "darwin-amd64": "macosx_12_0_x86_64",
    "darwin-arm64": "macosx_12_0_arm64",
}
HOST_OS = {"win32": "windows", "linux": "linux", "darwin": "darwin"}
HOST_ARCH = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64"}


def host_target() -> str:
    return f"{HOST_OS.get(sys.platform, sys.platform)}-{HOST_ARCH.get(platform.machine().lower(), platform.machine())}"


class FoxBinaries(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict) -> None:
        if self.target_name != "wheel":
            return
        target = os.environ.get("FOX_TARGET") or host_target()
        if target not in PLATFORM_TAGS:
            raise ValueError(f"Can't build Fox for {target!r}. Set FOX_TARGET to one of: {', '.join(PLATFORM_TAGS)}")
        goos, goarch = target.split("-")
        suffix = ".exe" if goos == "windows" else ""
        root = Path(self.root)
        out = root / "build" / "fox-bin" / target
        out.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "CGO_ENABLED": "0", "GOOS": goos, "GOARCH": goarch}
        flags = f"-s -w -X main.version={self.metadata.version}"
        builds = (
            ("fox-tui", root / "tui", "./cmd/fox", "foxharness/bin"),
            ("sandboxd", root / "foxharness" / "sandbox" / "sandboxd", ".", "foxharness/sandbox/sandboxd"),
        )
        for name, folder, package, dest in builds:
            binary = out / f"{name}{suffix}"
            subprocess.run(["go", "build", "-trimpath", "-ldflags", flags, "-o", str(binary), package],
                           cwd=folder, env=env, check=True)
            build_data["force_include"][str(binary)] = f"{dest}/{binary.name}"
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{PLATFORM_TAGS[target]}"
