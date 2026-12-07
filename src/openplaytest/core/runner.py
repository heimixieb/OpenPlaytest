"""Process and virtual-display lifecycle for local playtests."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from openplaytest.config import RunnerConfig
from openplaytest.types import DisplayRunner


def to_wine_path(posix_path: str | Path) -> str:
    """Map an absolute POSIX path onto Wine's default Z: drive."""
    path = str(posix_path)
    if not path.startswith("/"):
        raise ValueError("Wine path conversion requires an absolute POSIX path")
    return "Z:" + path.replace("/", "\\")


class LocalProcessRunner:
    backend = "local"

    def __init__(self, cfg: RunnerConfig) -> None:
        self.cfg = cfg
        self.server: subprocess.Popen[bytes] | None = None
        self.client: subprocess.Popen[bytes] | None = None
        self._started = False

    def _environment(self) -> dict[str, str]:
        return {**os.environ, **self.cfg.env}

    def _launch(self, cmd: list[str], log_path: str = "") -> subprocess.Popen[bytes] | None:
        if not cmd:
            return None
        env = self._environment()
        if not log_path:
            return subprocess.Popen(cmd, cwd=self.cfg.cwd, env=env)
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as log:
            return subprocess.Popen(
                cmd, cwd=self.cfg.cwd, env=env, stdout=log, stderr=subprocess.STDOUT
            )

    @staticmethod
    def _terminate(process: subprocess.Popen[bytes] | None) -> None:
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def _metadata(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "server_pid": self.server.pid if self.server is not None else None,
            "client_pid": self.client.pid if self.client is not None else None,
        }

    def start(self) -> dict[str, Any]:
        if self.is_alive():
            return self._metadata()
        if self._started:
            self.stop()
        try:
            self.server = self._launch(self.cfg.server_cmd, self.cfg.server_log_path)
            self.client = self._launch(self.cfg.client_cmd, self.cfg.client_log_path)
        except BaseException:
            self.stop()
            raise
        self._started = True
        return self._metadata()

    def is_alive(self) -> bool:
        return self._started and all(
            process is None or process.poll() is None for process in (self.server, self.client)
        ) and (not self.cfg.client_cmd or self.client is not None) and (
            not self.cfg.server_cmd or self.server is not None
        )

    def restart_client(self) -> dict[str, Any]:
        if not self._started:
            return self.start()
        self._terminate(self.client)
        self.client = None
        self.client = self._launch(self.cfg.client_cmd, self.cfg.client_log_path)
        return self._metadata()

    def stop(self) -> None:
        self._started = False
        try:
            self._terminate(self.client)
            self.client = None
        finally:
            self._terminate(self.server)
            self.server = None


class WindowsVDDRunner(LocalProcessRunner):
    backend = "windows_vdd"

    def _environment(self) -> dict[str, str]:
        return {
            **super()._environment(),
            "OPENPLAYTEST_DISPLAY_BACKEND": self.backend,
            "OPENPLAYTEST_RESOLUTION": self.cfg.resolution,
        }

    def _metadata(self) -> dict[str, Any]:
        return {**super()._metadata(), "resolution": self.cfg.resolution}


class LinuxXvfbWineRunner(LocalProcessRunner):
    backend = "linux_xvfb_wine"

    def __init__(self, cfg: RunnerConfig) -> None:
        super().__init__(cfg)
        self.xvfb: subprocess.Popen[bytes] | None = None

    def _environment(self) -> dict[str, str]:
        env = super()._environment()
        env["DISPLAY"] = self.cfg.display
        if self.cfg.wine_prefix:
            env["WINEPREFIX"] = str(Path(self.cfg.wine_prefix).expanduser().resolve())
        else:
            env.setdefault("WINEPREFIX", str(Path.home() / ".wine"))
        cwd = Path(self.cfg.cwd).resolve().as_posix()
        if cwd.startswith("/"):
            env.setdefault("WINEPATH", to_wine_path(cwd))
        else:
            env.setdefault("WINEPATH", str(Path(self.cfg.cwd).resolve()))
        if self.cfg.use_dxvk:
            env.setdefault("DXVK_HUD", "fps")
            env.setdefault("WINEDLLOVERRIDES", "dxgi,d3d11=n,b")
        return env

    def build_xvfb_cmd(self) -> list[str]:
        display = self.cfg.display.split(".", 1)[0]
        resolution = self.cfg.resolution
        if resolution.count("x") == 1:
            resolution += "x24"
        return ["Xvfb", display, "-screen", "0", resolution, "-nolisten", "tcp"]

    def _wait_for_display(self) -> None:
        if self.xvfb is None:
            raise RuntimeError("Xvfb has not been started")
        display_number = self.cfg.display.split(".", 1)[0].removeprefix(":")
        address = f"/tmp/.X11-unix/X{display_number}"
        deadline = time.monotonic() + self.cfg.ready_timeout_sec
        while self.xvfb.poll() is None:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(0.1)
                try:
                    connection.connect(address)
                    return
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Xvfb display {self.cfg.display} is not ready") from exc
            time.sleep(0.05)
        raise RuntimeError(f"Xvfb exited with code {self.xvfb.returncode}")

    def start(self) -> dict[str, Any]:
        if self.is_alive():
            return self._metadata()
        self.stop()
        try:
            if sys.platform.startswith("linux") and (self.cfg.client_cmd or self.cfg.server_cmd):
                self.xvfb = self._launch(self.build_xvfb_cmd())
                self._wait_for_display()
            return super().start()
        except BaseException:
            self.stop()
            raise

    def is_alive(self) -> bool:
        return super().is_alive() and (self.xvfb is None or self.xvfb.poll() is None)

    def _metadata(self) -> dict[str, Any]:
        return {
            **super()._metadata(),
            "display": self.cfg.display,
            "resolution": self.cfg.resolution,
            "xvfb_pid": self.xvfb.pid if self.xvfb is not None else None,
        }

    def stop(self) -> None:
        try:
            super().stop()
        finally:
            self._terminate(self.xvfb)
            self.xvfb = None


def build_runner(cfg: RunnerConfig) -> DisplayRunner:
    runners = {
        "local": LocalProcessRunner,
        "windows_vdd": WindowsVDDRunner,
        "linux_xvfb_wine": LinuxXvfbWineRunner,
    }
    try:
        runner = runners[cfg.backend]
    except KeyError as exc:
        raise ValueError(f"Unknown display backend: {cfg.backend}") from exc
    return runner(cfg)
