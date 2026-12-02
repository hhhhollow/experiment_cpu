"""Local HTTP JSON API and static asset server for the Virtual Trainer Board."""

from __future__ import annotations

import json
import mimetypes
import socket
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .experiments import EXPERIMENTS, ISA_SUMMARY, TABLE_3_1_ROWS
from .hardware import (
    ALU_OPS_TABLE,
    TrainerMachine,
    decode_microinstruction,
    encode_microinstruction,
    sample_oscilloscope,
)
from .hardware.machine import PATCH_JUMPERS, PATCH_SOURCES

WEB_DIR = Path(__file__).resolve().parent / "web"


def _uint(value: Any, bits: int, name: str, base: int = 10) -> int:
    if isinstance(value, str):
        value = int(value, base)
    if type(value) is not int or not 0 <= value < (1 << bits):
        raise ValueError(f"{name} must be an unsigned {bits}-bit integer")
    return value


def _rom_word(row: dict) -> int:
    if row.get("word") is not None:
        word = _uint(row["word"], 32, "word")
        if "hex" in row and _uint(row["hex"], 32, "hex", 16) != word:
            raise ValueError("Conflicting word and hex values")
        return word
    return _uint(row["hex"], 32, "hex", 16)


def _set_rom_label(labels: dict[int, str], addr: int, label: Any) -> None:
    if label is None:
        return
    if not isinstance(label, str):
        raise ValueError("ROM label must be text")
    if label:
        labels[addr] = label
    else:
        labels.pop(addr, None)


def _import_rom(machine: TrainerMachine, body: dict) -> int:
    replace = body.get("replace_all", True)
    if type(replace) is not bool or ("rows" in body) == ("words" in body):
        raise ValueError("Supply one rows or words array and a boolean replace_all")
    words = [0] * 128 if replace else machine.cm.copy()
    labels = {} if replace else machine.cm_labels.copy()
    seen: set[int] = set()
    if "rows" in body:
        rows = body["rows"]
        if not isinstance(rows, list):
            raise ValueError("rows must be a list")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Each ROM row must be an object")
            addr = _uint(row["addr"], 7, "addr")
            if addr in seen:
                raise ValueError(f"Duplicate ROM address {addr:02X}")
            seen.add(addr)
            words[addr] = _rom_word(row)
            _set_rom_label(labels, addr, row.get("label"))
    else:
        values = body["words"]
        label_map = body.get("labels", {})
        if not isinstance(values, list) or len(values) > 128 or not isinstance(label_map, dict):
            raise ValueError("Expected up to 128 words and a labels object")
        for addr, value in enumerate(values):
            words[addr] = _uint(value, 32, "word", 16)
            seen.add(addr)
        # Legacy images use either decimal keys or hex keys.
        hex_keys = any(not k.isdecimal() or (len(k) == 2 and k.startswith("0")) for k in label_map)
        for key, label in label_map.items():
            addr = _uint(key, 7, "label address", 16 if hex_keys or key.lower().startswith("0x") else 10)
            _set_rom_label(labels, addr, label)
            seen.add(addr)
    machine.cm, machine.cm_labels = words, labels
    return len(seen)


class TrainerServerState:
    """Thread-safe holder around the single TrainerMachine instance."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.machine = TrainerMachine()


def _make_handler(state: TrainerServerState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep terminal output clean; only log errors
            if args and str(args[1]).startswith(("4", "5")):
                super().log_message(format, *args)

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            body = json.loads(raw.decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return body

        def _serve_static(self, rel_path: str) -> None:
            if rel_path in ("", "/"):
                rel_path = "index.html"
            rel_path = rel_path.lstrip("/")
            full = (WEB_DIR / rel_path).resolve()
            if not full.is_relative_to(WEB_DIR) or not full.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return
            mime, _ = mimetypes.guess_type(str(full))
            data = full.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            if rel_path.startswith("assets/"):
                self.send_header("Cache-Control", "public, max-age=86400")
            else:
                self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/state":
                with state.lock:
                    self._send_json(state.machine.get_state())
                return

            if path == "/api/experiments":
                self._send_json({
                    "experiments": EXPERIMENTS,
                    "table_3_1": TABLE_3_1_ROWS,
                    "alu_ops": ALU_OPS_TABLE,
                    "isa": ISA_SUMMARY,
                })
                return

            if path == "/api/patch":
                self._send_json({"inputs": PATCH_JUMPERS, "sources": PATCH_SOURCES})
                return

            if path == "/api/cm":
                with state.lock:
                    rows = []
                    for addr in range(128):
                        word = state.machine.cm[addr]
                        dec = decode_microinstruction(word)
                        b1, b2, b3, b4 = dec.to_bytes_4()
                        rows.append({
                            "addr": addr,
                            "word": word,
                            "hex": f"{word:08X}",
                            "chips": [b1, b2, b3, b4],
                            "label": state.machine.cm_labels.get(addr, ""),
                            "desc": dec.describe() if word else "00000000 (空)",
                            "fields": {
                                "s": dec.s, "m": dec.m, "cs": dec.cs, "we": dec.we, "dz": dec.dz,
                                "a": dec.a, "b": dec.b, "ldri": dec.ldri, "ldar": dec.ldar,
                                "ld1": dec.ld1, "ys": dec.ys, "tj": dec.tj, "ld3": dec.ld3,
                                "p": dec.p, "ldcy": dec.ldcy, "next_addr": dec.next_addr,
                            },
                        })
                    self._send_json({"rows": rows, "uar": state.machine.uar})
                return

            if path == "/api/scope":
                qs = urllib.parse.parse_qs(parsed.query)
                ch1 = qs.get("ch1", ["T4"])[0]
                ch2 = qs.get("ch2", ["CN+8"])[0]
                try:
                    tb = float(qs.get("timebase", ["100"])[0])
                except ValueError:
                    tb = 100.0
                with state.lock:
                    data = sample_oscilloscope(state.machine, ch1=ch1, ch2=ch2, timebase_ns_per_div=tb)
                self._send_json(data)
                return

            self._serve_static(path)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except ValueError as exc:
                self._send_json({"error": f"Invalid JSON: {exc}"}, status=400)
                return

            try:
                with state.lock:
                    m = state.machine

                    if path == "/api/switch":
                        name = str(body["name"])
                        if "value" in body and body["value"] is not None:
                            m.set_switch(name, int(body["value"]))
                        else:
                            m.toggle_switch(name)
                        self._send_json(m.get_state())
                        return

                    if path == "/api/sw_byte":
                        m.set_sw_byte(int(body["value"]))
                        self._send_json(m.get_state())
                        return

                    if path == "/api/switches/clear":
                        m.clear_switches()
                        self._send_json(m.get_state())
                        return

                    if path == "/api/patch":
                        m.set_patch(body["pin"], body["source"])
                        self._send_json(m.get_state())
                        return

                    if path == "/api/jumper":
                        name = str(body["name"])
                        if "position" in body and body["position"] is not None:
                            m.set_jumper(name, str(body["position"]))
                        else:
                            m.toggle_jumper(name)
                        self._send_json(m.get_state())
                        return

                    if path == "/api/board":
                        m.set_c_board_connected(bool(body["c_board_connected"]))
                        self._send_json(m.get_state())
                        return

                    if path == "/api/button":
                        btn = str(body["button"]).upper()
                        if btn == "KQD":
                            m.press_kqd()
                        elif btn == "CLR":
                            m.press_clr()
                        elif btn == "K40":
                            m.press_k40()
                        elif btn == "INTR":
                            m.press_intr()
                        else:
                            raise ValueError(f"Unknown button: {btn}")
                        self._send_json(m.get_state())
                        return

                    if path == "/api/tick":
                        count = max(1, min(64, int(body.get("count", 1))))
                        for _ in range(count):
                            if not m.running:
                                break
                            m.step_cycle()
                        self._send_json(m.get_state())
                        return

                    if path == "/api/run":
                        max_cycles = max(1, min(1000, int(body.get("max_cycles", 300))))
                        m.run_until_stop(max_cycles=max_cycles)
                        self._send_json(m.get_state())
                        return

                    if path == "/api/preset":
                        exp = int(body["exp"])
                        m.apply_experiment_preset(exp)
                        self._send_json(m.get_state())
                        return

                    if path == "/api/ram/write":
                        if "values" in body:
                            start = int(body.get("start_addr", 0))
                            vals = [int(v) & 0xFF for v in body["values"]]
                            m.ram.load_bytes(start, vals)
                        else:
                            m.ram.write(int(body["addr"]), int(body["value"]))
                        self._send_json(m.get_state())
                        return

                    if path == "/api/ram/clear":
                        m.ram.clear()
                        self._send_json(m.get_state())
                        return

                    if path == "/api/cm/write":
                        addr = _uint(body["addr"], 7, "addr")
                        label = body.get("label")
                        if label is not None and not isinstance(label, str):
                            raise ValueError("ROM label must be text")
                        if "word" in body or "hex" in body:
                            word = _rom_word(body)
                        else:
                            fields = body["fields"]
                            if not isinstance(fields, dict):
                                raise ValueError("fields must be an object")
                            widths = {"s": 4, "a": 2, "b": 3, "ys": 2, "p": 4, "next_addr": 7}
                            word = encode_microinstruction(**{
                                key: _uint(value, widths.get(key, 1), key) for key, value in fields.items()
                            })
                        m.set_cm_word(addr, word, label=label)
                        self._send_json({"ok": True, "addr": addr, "word": word, "hex": f"{word:08X}"})
                        return

                    if path == "/api/cm/reset":
                        m.reset_cm_factory()
                        self._send_json({"ok": True})
                        return

                    if path == "/api/cm/import":
                        imported = _import_rom(m, body)
                        self._send_json({"ok": True, "imported": imported})
                        return

                    if path == "/api/reset":
                        m.power_reset()
                        self._send_json(m.get_state())
                        return

                self._send_json({"error": f"Unknown endpoint: {path}"}, status=404)
            except (KeyError, TypeError, ValueError) as exc:
                self._send_json({"error": str(exc)}, status=400)

    return Handler


def find_free_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    return preferred


def create_server(host: str = "127.0.0.1", port: int = 8765) -> tuple[ThreadingHTTPServer, int]:
    actual_port = find_free_port(host, port)
    state = TrainerServerState()
    httpd = ThreadingHTTPServer((host, actual_port), _make_handler(state))
    return httpd, actual_port
