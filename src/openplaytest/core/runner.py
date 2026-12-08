"""Process and virtual-display lifecycle for local playtests."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

from openplaytest.config import RunnerConfig
from openplaytest.plugins import instantiate_plugin
from openplaytest.types import DisplayRunner


def _format_exit_code(code: int | None) -> str:
    if code is None:
        return ""
    if code < 0 or code >= 0x80000000:
        return f"{code} (0x{code & 0xFFFFFFFF:08X})"
    return str(code)


def _read_log_tail(path: str, tail_lines: int) -> list[str]:
    if not path or tail_lines <= 0:
        return []
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as log:
            return [line.rstrip("\r\n") for line in deque(log, maxlen=tail_lines)]
    except OSError:
        return []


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
        self._startup_exit_codes: dict[str, int] = {}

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
        self._startup_exit_codes.clear()
        if self._started:
            self.stop()
        try:
            self.server = self._launch(self.cfg.server_cmd, self.cfg.server_log_path)
            self.client = self._launch(self.cfg.client_cmd, self.cfg.client_log_path)
        except BaseException:
            self._cleanup_failed_start()
            raise
        self._started = True
        return self._metadata()

    def is_alive(self) -> bool:
        return self._started and all(
            process is None or process.poll() is None for process in (self.server, self.client)
        ) and (not self.cfg.client_cmd or self.client is not None) and (
            not self.cfg.server_cmd or self.server is not None
        )

    def exit_codes(self) -> dict[str, int | None]:
        return {
            "client": self.client.poll() if self.client is not None else None,
            "server": self.server.poll() if self.server is not None else None,
        }

    def _cleanup_failed_start(self) -> None:
        self._startup_exit_codes.update(
            (name, code) for name, code in self.exit_codes().items() if code is not None
        )
        self.stop()

    def crash_diagnostics(self, *, tail_lines: int = 20) -> dict[str, Any]:
        alive = self.is_alive()
        exit_codes = {**self.exit_codes(), **self._startup_exit_codes}
        formatted = {name: _format_exit_code(code) for name, code in exit_codes.items()}
        exited = [
            f"{name} exited with code {formatted[name]}"
            for name, code in exit_codes.items() if code is not None
        ]
        return {
            "alive": alive,
            "exit_codes": exit_codes,
            "formatted_exit_codes": formatted,
            "client_log_tail": _read_log_tail(self.cfg.client_log_path, tail_lines),
            "server_log_tail": _read_log_tail(self.cfg.server_log_path, tail_lines),
            "summary": ", ".join(exited) or (
                "Runner is alive" if alive else "Runner is not running"
            ),
        }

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
        self._startup_exit_codes.clear()
        self.stop()
        try:
            if sys.platform.startswith("linux") and (self.cfg.client_cmd or self.cfg.server_cmd):
                self.xvfb = self._launch(self.build_xvfb_cmd())
                self._wait_for_display()
            return super().start()
        except BaseException:
            self._cleanup_failed_start()
            raise

    def is_alive(self) -> bool:
        return super().is_alive() and (self.xvfb is None or self.xvfb.poll() is None)

    def exit_codes(self) -> dict[str, int | None]:
        return {**super().exit_codes(), "xvfb": self.xvfb.poll() if self.xvfb is not None else None}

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


def build_runner(cfg: RunnerConfig, full_config: Any = None) -> DisplayRunner:
    if cfg.plugin:
        return instantiate_plugin(
            cfg.plugin, group="openplaytest.runners", cfg=cfg, full_config=full_config
        )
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
