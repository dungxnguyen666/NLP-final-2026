"""Offline KaTeX HTML-to-PDF renderer via persistent headless Chrome/Edge CDP.

Falls back cleanly (returning ``None``) whenever no Chromium binary or bundled
KaTeX assets are available, or if CDP rendering fails, so callers can drop back
to ``pymupdf.Story``.
"""

from __future__ import annotations

import atexit
import base64
import json
import logging
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[1]


def find_katex_dist_dir() -> Path | None:
    """Locate bundled offline KaTeX dist directory containing katex.min.css and katex.min.js."""
    candidates: list[Path] = []
    env_dir = os.getenv("KATEX_DIST_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(REPO_ROOT / "frontend" / "node_modules" / "katex" / "dist")
    candidates.append(REPO_ROOT / "backend" / "assets" / "katex")

    for candidate in candidates:
        if (candidate / "katex.min.css").is_file() and (candidate / "katex.min.js").is_file():
            return candidate.resolve()
    return None


def find_chromium_executable() -> str | None:
    """Locate a local Chrome/Edge/Chromium executable for headless PDF printing."""
    if os.getenv("PDF_RENDER_ENGINE", "").strip().lower() == "pymupdf":
        return None

    for env_key in ("CHROMIUM_EXECUTABLE", "CHROME_PATH"):
        raw = os.getenv(env_key, "").strip()
        if raw and Path(raw).is_file():
            return raw

    candidates: list[str] = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    local_app_data = os.getenv("LOCALAPPDATA", "")
    if local_app_data:
        candidates.append(str(Path(local_app_data) / "Google" / "Chrome" / "Application" / "chrome.exe"))
    candidates.extend(
        [
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ]
    )
    for path in candidates:
        if Path(path).is_file():
            return path

    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    return None


def is_chromium_katex_available() -> bool:
    """Return True when both a Chromium executable and offline KaTeX assets exist."""
    return bool(find_chromium_executable() and find_katex_dist_dir())


class _SimpleCDPWebSocket:
    """Minimal stdlib RFC 6455 WebSocket client for localhost Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 20.0) -> None:
        rest = ws_url.split("ws://", 1)[1]
        host_port, path = rest.split("/", 1)
        host, port_str = host_port.split(":", 1)
        self.sock = socket.create_connection((host, int(port_str)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP WebSocket handshake closed unexpectedly")
            buf += chunk
        header, self._extra = buf.split(b"\r\n\r\n", 1)
        first_line = header.split(b"\r\n", 1)[0]
        if b"101" not in first_line:
            raise ConnectionError(f"CDP WebSocket handshake rejected: {first_line!r}")
        self._msg_id = 0

    def _recv_exact(self, n: int) -> bytes:
        out = bytearray()
        if self._extra:
            take = min(n, len(self._extra))
            out.extend(self._extra[:take])
            self._extra = self._extra[take:]
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise ConnectionError("CDP WebSocket connection closed (EOF)")
            out.extend(chunk)
        return bytes(out)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send(self, method: str, params: dict[str, Any] | None = None) -> int:
        self._msg_id += 1
        payload = json.dumps(
            {"id": self._msg_id, "method": method, "params": params or {}}
        ).encode("utf-8")
        self._send_frame(0x1, payload)
        return self._msg_id

    def recv_msg(self) -> dict[str, Any]:
        chunks = bytearray()
        while True:
            b1, b2 = self._recv_exact(2)
            fin = (b1 & 0x80) != 0
            opcode = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else b""
            data = self._recv_exact(length)
            if masked:
                data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                raise ConnectionError("CDP WebSocket closed by browser")
            if opcode == 0x9:  # ping -> pong
                self._send_frame(0xA, data)
                continue
            if opcode == 0xA:  # pong
                continue
            chunks.extend(data)
            if fin:
                return json.loads(chunks.decode("utf-8"))

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        cid = self.send(method, params)
        while True:
            msg = self.recv_msg()
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error in {method}: {msg['error']}")
                return msg.get("result", {})

    def wait_event(self, event_name: str, *, timeout: float = 20.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Timed out waiting for CDP event {event_name}")
            self.sock.settimeout(remaining)
            msg = self.recv_msg()
            if msg.get("method") == event_name:
                return msg.get("params", {})

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


class _ChromiumPdfWorker:
    """Thread-safe persistent headless Chromium process communicating via CDP."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._exe: str | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._ws: _SimpleCDPWebSocket | None = None
        self._tmpdir: tempfile.TemporaryDirectory[str] | None = None

    def _is_alive(self) -> bool:
        return (
            self._proc is not None
            and self._proc.poll() is None
            and self._ws is not None
        )

    def _shutdown_locked(self) -> None:
        if self._ws is not None:
            self._ws.close()
            self._ws = None
        if self._proc is not None:
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(self._proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                else:
                    self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._tmpdir is not None:
            try:
                self._tmpdir.cleanup()
            except Exception:
                pass
            self._tmpdir = None
        self._exe = None

    def _start_locked(self, executable: str) -> None:
        self._shutdown_locked()
        tmpdir = tempfile.TemporaryDirectory(prefix="katex_pdf_", ignore_cleanup_errors=True)
        td_path = Path(tmpdir.name)
        profile_dir = td_path / "profile"
        profile_dir.mkdir(parents=True, exist_ok=True)

        args = [
            executable,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--remote-debugging-port=0",
            f"--user-data-dir={profile_dir}",
            "about:blank",
        ]
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        proc = subprocess.Popen(args, **popen_kwargs)
        self._tmpdir = tmpdir
        self._proc = proc
        self._exe = executable

        port: int | None = None
        dap_path = profile_dir / "DevToolsActivePort"
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"Headless browser exited early (code={proc.returncode})")
            if dap_path.is_file():
                lines = dap_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                if lines and lines[0].strip().isdigit():
                    port = int(lines[0].strip())
                    break
            time.sleep(0.05)

        if port is None:
            raise TimeoutError("Timed out waiting for headless browser DevToolsActivePort")

        targets_raw = urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5).read()
        targets = json.loads(targets_raw.decode("utf-8"))
        page_ws = next(
            (t["webSocketDebuggerUrl"] for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")),
            None,
        )
        if not page_ws:
            raise RuntimeError("No page target found in headless browser CDP target list")

        ws = _SimpleCDPWebSocket(page_ws, timeout=20.0)
        ws.call("Page.enable")
        self._ws = ws

    def _render_once_locked(self, html_content: str, *, timeout: float) -> bytes:
        assert self._ws is not None and self._tmpdir is not None
        html_path = Path(self._tmpdir.name) / "render.html"
        html_path.write_text(html_content, encoding="utf-8")
        self._ws.sock.settimeout(timeout)
        self._ws.call("Page.navigate", {"url": html_path.as_uri()})
        self._ws.wait_event("Page.loadEventFired", timeout=timeout)
        self._ws.call(
            "Runtime.evaluate",
            {
                "expression": "Promise.resolve(window.__katexReady).then(() => document.fonts.ready)",
                "awaitPromise": True,
            },
        )
        result = self._ws.call(
            "Page.printToPDF",
            {
                "printBackground": True,
                "preferCSSPageSize": True,
                "displayHeaderFooter": False,
            },
        )
        pdf_bytes = base64.b64decode(result["data"])
        if not pdf_bytes.startswith(b"%PDF-"):
            raise RuntimeError("CDP Page.printToPDF returned invalid PDF header")
        return pdf_bytes

    def render(self, executable: str, html_content: str, *, timeout: float = 20.0) -> bytes | None:
        with self._lock:
            for attempt in range(2):
                try:
                    if not self._is_alive() or self._exe != executable:
                        self._start_locked(executable)
                    return self._render_once_locked(html_content, timeout=timeout)
                except Exception as exc:
                    logger.warning(
                        "Chromium KaTeX PDF render attempt %d failed: %s",
                        attempt + 1,
                        exc,
                    )
                    self._shutdown_locked()
            return None

    def shutdown(self) -> None:
        with self._lock:
            self._shutdown_locked()


_WORKER = _ChromiumPdfWorker()


def shutdown_pdf_worker() -> None:
    """Terminate the persistent headless Chromium PDF worker if running."""
    _WORKER.shutdown()


atexit.register(shutdown_pdf_worker)


def render_html_to_pdf_chromium(html_content: str, *, timeout: float = 20.0) -> bytes | None:
    """Render KaTeX HTML to A4 PDF bytes via headless Chromium, or None to trigger fallback."""
    executable = find_chromium_executable()
    if not executable:
        return None
    return _WORKER.render(executable, html_content, timeout=timeout)
