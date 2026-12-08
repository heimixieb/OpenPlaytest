"""Zero-dependency tkinter 2D visual TownSquare RPG demo with openplaytest-rpc/1.1."""

from __future__ import annotations

import argparse
import base64
import os
import sys
import time
from pathlib import Path
from typing import Any

from openplaytest.adapters import L2AdapterServer
from openplaytest.core.visual_diff import encode_png_rgb
from openplaytest.demos.buggy_demo import TownSquare


class VisualTownSquare(TownSquare):
    """TownSquare game state enhanced with recent visual event telemetry for 2D rendering."""

    def __init__(
        self,
        client_log: Path,
        server_log: Path,
        *,
        shared_room_file: Path | None = None,
    ) -> None:
        super().__init__(client_log, server_log, shared_room_file=shared_room_file)
        self.last_event: str = "Ready — awaiting AI playtest actions"
        self.event_count: int = 0
        self.time_scale: float = 1.0

    def set_time_scale(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = float(params.get("scale", 1.0))
        clamped = max(0.1, min(10.0, raw))
        with self.lock:
            self.time_scale = clamped
        return {"ok": True, "scale": clamped}

    def capture_frame(self, params: dict[str, Any]) -> dict[str, Any]:
        max_width = max(32, min(960, int(params.get("max_width", 320))))
        width = min(max_width, 320)
        height = max(18, int(width * 9 / 16))
        with self.lock:
            rgb = self.synthetic_rgb or (27, 58, 45)
        r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
        raw_rgb = bytes([r, g, b]) * (width * height)
        png_bytes = encode_png_rgb(width, height, raw_rgb)
        return {
            "width": width,
            "height": height,
            "format": "png",
            "data_b64": base64.b64encode(png_bytes).decode("ascii"),
        }

    def invoke_action(self, params: dict[str, Any]) -> dict[str, Any]:
        result = super().invoke_action(params)
        action = str(params.get("action") or "")
        if action == "click":
            action = f"click:{params.get('target_id', '')}"
        with self.lock:
            self.event_count += 1
            if result.get("ok"):
                self.last_event = f"#{self.event_count} {action} -> OK"
            else:
                self.last_event = f"#{self.event_count} {action} -> {result.get('detail', 'ERR')}"
        return result


def _run_tk_ui(game: VisualTownSquare, port: int, step_delay_ms: int = 60) -> None:
    import tkinter as tk

    root = tk.Tk()
    root.title(f"OpenPlaytest Visual Demo — TownSquare (L2 :{port})")
    root.geometry("760x440")
    root.configure(bg="#0b0e14")
    root.resizable(False, False)

    canvas = tk.Canvas(root, width=760, height=440, bg="#0b0e14", highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    def _on_click(action: str) -> None:
        game.invoke_action({"action": action})

    btn_rects: list[tuple[int, int, int, int, str]] = [
        (20, 120, 132, 154, "open_bag"),
        (20, 168, 132, 202, "open_buggy_panel"),
        (20, 216, 132, 250, "send_unknown_rpc"),
        (20, 264, 132, 298, "reset_scene"),
    ]

    def _canvas_click(event: Any) -> None:
        for x0, y0, x1, y1, action in btn_rects:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                _on_click(action)
                return

    canvas.bind("<Button-1>", _canvas_click)

    def _redraw() -> None:
        if game.done.is_set():
            root.destroy()
            return
        with game.lock:
            pos = game.position
            fps = game.fps
            mem = game.memory_mb
            panels = list(game.active_panels)
            rgb = game.synthetic_rgb
            at_wall = game.at_wall
            last_event = game.last_event
            err_count = len(game.errors)

        canvas.delete("all")
        is_blank_bug = rgb == (130, 130, 130)

        # Sky & TownSquare map background
        canvas.create_rectangle(0, 0, 760, 440, fill="#111827", outline="")
        canvas.create_rectangle(160, 72, 740, 384, fill="#1b3a2d", outline="#2e5947", width=2)
        # Cobblestone plaza grid
        for gx in range(200, 740, 48):
            canvas.create_line(gx, 72, gx, 384, fill="#224737")
        for gy in range(112, 384, 48):
            canvas.create_line(160, gy, 740, gy, fill="#224737")
        # Stone wall barrier on right side
        canvas.create_rectangle(670, 72, 740, 384, fill="#334155", outline="#64748b", width=2)
        canvas.create_text(
            705, 228, text="WALL", fill="#cbd5e1", font=("Consolas", 11, "bold"), angle=90
        )

        # Top HUD bar
        canvas.create_rectangle(0, 0, 760, 56, fill="#0d111a", outline="#232d42")
        canvas.create_text(
            20, 28, anchor="w", text="OpenPlaytest · TownSquare 2D Visual Demo",
            fill="#ecf2fc", font=("Segoe UI", 12, "bold"),
        )
        fps_color = "#10b981" if fps >= 30 else "#f43f5e"
        mem_color = "#38bdf8" if mem < 500 else "#f59e0b"
        canvas.create_text(
            520, 28, anchor="w", text=f"FPS: {fps:.1f}", fill=fps_color, font=("Consolas", 11, "bold")
        )
        canvas.create_text(
            625, 28, anchor="w", text=f"MEM: {mem:.0f} MB", fill=mem_color, font=("Consolas", 11, "bold")
        )

        # Left semantic UI sidebar
        canvas.create_rectangle(12, 72, 144, 384, fill="#141a27", outline="#232d42", width=1.5)
        canvas.create_text(
            78, 94, text="SEMANTIC UI", fill="#9fb0cc", font=("Consolas", 9, "bold")
        )
        buttons = [
            (20, 120, 132, 154, "Bag", "#38bdf8", "Bag" in panels),
            (20, 168, 132, 202, "Journal (!)", "#f43f5e", "BuggyJournal" in panels),
            (20, 216, 132, 250, "Trade (RPC)", "#f59e0b", False),
            (20, 264, 132, 298, "Reset Scene", "#10b981", False),
        ]
        for x0, y0, x1, y1, text, accent, active in buttons:
            fill = "#1f2b40" if active else "#172030"
            canvas.create_rectangle(x0, y0, x1, y1, fill=fill, outline=accent, width=2 if active else 1.2)
            canvas.create_text(
                (x0 + x1) // 2, (y0 + y1) // 2, text=text, fill="#ecf2fc", font=("Segoe UI", 9, "bold")
            )

        # Player avatar mapped from world position
        px = min(650, max(195, int(195 + (pos[0] - 8.0) * 180)))
        py = 228
        avatar_fill = "#f59e0b" if at_wall else "#38bdf8"
        canvas.create_oval(px - 18, py - 18, px + 18, py + 18, fill=avatar_fill, outline="#ecf2fc", width=2)
        canvas.create_text(px, py - 30, text="HERO", fill="#ecf2fc", font=("Consolas", 9, "bold"))
        if at_wall:
            canvas.create_rectangle(px - 75, py + 28, px + 75, py + 54, fill="#7c2d12", outline="#f59e0b")
            canvas.create_text(
                px, py + 41, text="STUCK AT WALL!", fill="#fef3c7", font=("Consolas", 9, "bold")
            )

        # Active Bag panel
        if "Bag" in panels:
            canvas.create_rectangle(240, 118, 560, 322, fill="#111622", outline="#38bdf8", width=2)
            canvas.create_text(
                400, 146, text="INVENTORY BAG (OK)", fill="#38bdf8", font=("Consolas", 11, "bold")
            )
            for idx, item in enumerate(("Iron Sword", "Health Potion x5", "Town Map")):
                canvas.create_rectangle(
                    268, 174 + idx * 42, 532, 206 + idx * 42, fill="#1a2233", outline="#32405c"
                )
                canvas.create_text(
                    284, 190 + idx * 42, anchor="w", text=item, fill="#ecf2fc", font=("Segoe UI", 10)
                )

        # Visible grey-screen render bug overlay
        if is_blank_bug:
            canvas.create_rectangle(160, 72, 740, 384, fill="#828282", outline="#f43f5e", width=3)
            canvas.create_rectangle(215, 162, 685, 294, fill="#1e1b24", outline="#f43f5e", width=2)
            canvas.create_text(
                450, 204, text="VISUAL GLITCH: BLANK GREY SCREEN",
                fill="#fda4af", font=("Consolas", 13, "bold"),
            )
            canvas.create_text(
                450, 238, text="AttributeError: 'NoneType' object has no attribute 'journal_entries'",
                fill="#fecdd3", font=("Consolas", 9),
            )
            canvas.create_text(
                450, 266, text="Captured by OpenPlaytest Visual Sentinel + Dual-Side Blackbox",
                fill="#9fb0cc", font=("Segoe UI", 9),
            )

        # Bottom live action ticker
        canvas.create_rectangle(0, 396, 760, 440, fill="#0d111a", outline="#232d42")
        canvas.create_text(
            18, 418, anchor="w",
            text=f"L2 RPC v1.1 :{port}  |  {last_event}  |  Queued errors: {err_count}",
            fill="#9fb0cc", font=("Consolas", 9),
        )
        root.after(step_delay_ms, _redraw)

    def _on_close() -> None:
        game.done.set()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    root.after(20, _redraw)
    root.mainloop()


def _can_open_tk() -> bool:
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        return False
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=19731)
    parser.add_argument("--token", default=os.environ.get("OPENPLAYTEST_ADAPTER_TOKEN", ""))
    parser.add_argument("--client-log", type=Path, default=Path("runs/demo-client.log"))
    parser.add_argument("--server-log", type=Path, default=Path("runs/demo-server.log"))
    parser.add_argument("--shared-room-file", type=Path, default=None)
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run without opening a tkinter window (useful for CI or servers without DISPLAY)",
    )
    args = parser.parse_args(argv)
    for log in (args.client_log, args.server_log):
        log.parent.mkdir(parents=True, exist_ok=True)
        log.touch()

    game = VisualTownSquare(
        args.client_log, args.server_log, shared_room_file=args.shared_room_file
    )
    server = L2AdapterServer(
        port=args.port,
        token=args.token,
        engine="tkinter-visual-demo",
        handlers={
            "get_state": game.get_state,
            "dump_ui": game.dump_ui,
            "invoke_action": game.invoke_action,
            "drain_errors": game.drain_errors,
            "get_frame_stats": game.get_frame_stats,
            "reload_or_relogin": game.reload,
            "capture_frame": game.capture_frame,
            "set_time_scale": game.set_time_scale,
            "shutdown": game.shutdown,
        },
    )
    server.start()
    try:
        print(f"VisualTownSquare listening on 127.0.0.1:{server.port}", flush=True)
        if not args.headless and _can_open_tk():
            try:
                _run_tk_ui(game, server.port)
            except Exception as exc:
                print(
                    f"Visual window unavailable ({exc}); falling back to headless mode.",
                    file=sys.stderr,
                    flush=True,
                )
                game.done.wait()
        else:
            game.done.wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        time.sleep(0.02)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
