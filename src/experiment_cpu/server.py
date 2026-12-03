"""Local HTTP JSON API, autonomous backend clock, persistent 2816 EEPROM, and static server."""

from __future__ import annotations

from copy import deepcopy
import json
import mimetypes
import os
import socket
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .experiments import EXPERIMENTS, ISA_SUMMARY, TABLE_3_1_ROWS
from .hardware import (
    ALU_OPS_TABLE,
    TrainerMachine,
    VALID_GATE_OPS,
    decode_microinstruction,
    encode_microinstruction,
    get_probe_groups,
    sample_oscilloscope,
)
from .hardware.machine import (
    ACTIVE_HIGH_CONTROL_PINS,
    ACTIVE_LOW_BUS_CONTROL_PINS,
    MAR_INPUTS,
    PATCH_JUMPERS,
    SHIFT_INPUTS,
)
from .hardware.microcode import build_factory_microprogram

WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_JSON_BODY_BYTES = 1_048_576  # 1 MiB safety limit for JSON POST payloads
DEFAULT_EEPROM_PATH = Path.home() / ".experiment_cpu" / "cm_2816_eeprom.json"
_UNSET: Any = object()


class _PayloadTooLargeError(Exception):
    pass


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


def _parse_legacy_label_addr(raw_key: Any, use_decimal: bool) -> int:
    if not isinstance(raw_key, str):
        raise ValueError("label address must be a string")
    s = raw_key.strip()
    if not s:
        raise ValueError("label address cannot be empty")
    if use_decimal:
        return _uint(s, 7, "label address", 10)
    if s.endswith(("H", "h")) and not s.lower().startswith("0x"):
        s = s[:-1]
    return _uint(s, 7, "label address", 16)


def _legacy_labels_use_decimal(label_map: dict[Any, Any], explicit_base: Any) -> bool:
    if explicit_base is not None:
        if type(explicit_base) is not int or explicit_base not in (10, 16):
            raise ValueError("label_base must be 10 or 16")
        return explicit_base == 10
    if not label_map:
        return False
    saw_above_7f = False
    for k in label_map:
        if not isinstance(k, str):
            return False
        s = k.strip()
        if not s.isascii() or not s.isdecimal():
            return False
        if len(s) > 1 and s.startswith("0"):
            return False
        val = int(s, 10)
        if not 0 <= val < 128:
            return False
        if val >= 80:
            saw_above_7f = True
    return saw_above_7f


def _prepare_import_rom(machine: TrainerMachine, body: dict) -> tuple[list[int], dict[int, str], int]:
    """Validate and build candidate (words, labels, count) without mutating machine.cm."""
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
        use_decimal = _legacy_labels_use_decimal(label_map, body.get("label_base"))
        seen_labels: set[int] = set()
        for key, label in label_map.items():
            addr = _parse_legacy_label_addr(key, use_decimal)
            if addr in seen_labels:
                raise ValueError(f"Duplicate label address {addr:02X}")
            seen_labels.add(addr)
            _set_rom_label(labels, addr, label)
            seen.add(addr)
    return words, labels, len(seen)


def _import_rom(machine: TrainerMachine, body: dict) -> int:
    words, labels, count = _prepare_import_rom(machine, body)
    machine.cm, machine.cm_labels = words, labels
    return count


def _export_rom_payload_from(words: list[int], labels: dict[int, str]) -> dict[str, Any]:
    rows = []
    for addr in range(128):
        word = words[addr]
        label = labels.get(addr, "")
        if word != 0 or label:
            rows.append({"addr": addr, "hex": f"{word:08X}", "label": label})
    return {
        "format": "experiment_cpu_2816_rom_v1",
        "replace_all": True,
        "rows": rows,
    }


def _export_rom_payload(machine: TrainerMachine) -> dict[str, Any]:
    return _export_rom_payload_from(machine.cm, machine.cm_labels)


def _resolve_eeprom_path(eeprom_path: Any) -> Path | None:
    if eeprom_path is None:
        return None
    if eeprom_path is _UNSET:
        env = os.environ.get("EXPERIMENT_CPU_EEPROM_PATH")
        if env == "":
            return None
        return Path(env) if env else DEFAULT_EEPROM_PATH
    return Path(eeprom_path)


class TrainerServerState:
    """Thread-safe holder with autonomous backend clock and atomic 2816 EEPROM persistence."""

    def __init__(self, *, eeprom_path: Any = _UNSET) -> None:
        self.lock = threading.Lock()
        self._wake = threading.Condition(self.lock)
        self._stop = False
        self.machine = TrainerMachine()
        self.seq = 0
        self.eeprom_path: Path | None = _resolve_eeprom_path(eeprom_path)
        self._load_eeprom()
        self._clock_thread = threading.Thread(
            target=self._clock_loop, name="trainer-clock", daemon=True,
        )
        self._clock_thread.start()

    def _load_eeprom(self) -> None:
        if self.eeprom_path is None or not self.eeprom_path.is_file():
            return
        try:
            data = json.loads(self.eeprom_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _import_rom(self.machine, data)
        except Exception:
            # Fall back cleanly to factory ROM if persisted file is corrupted
            pass

    def _persist_rom_image(self, words: list[int], labels: dict[int, str]) -> None:
        """Atomically persist a candidate 2816 EEPROM image, cleaning up temp files on error."""
        if self.eeprom_path is None:
            return
        payload = json.dumps(_export_rom_payload_from(words, labels), ensure_ascii=False, indent=2)
        self.eeprom_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.eeprom_path.with_name(f".{self.eeprom_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.eeprom_path)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def commit_cm_change(self, new_words: list[int], new_labels: dict[int, str]) -> None:
        """Write candidate 2816 EEPROM to disk FIRST; only mutate live CM after persist succeeds."""
        self._persist_rom_image(new_words, new_labels)
        self.machine.cm = list(new_words)
        self.machine.cm_labels = dict(new_labels)

    def save_eeprom(self) -> None:
        """Atomically persist current 2816 EEPROM image to disk (must be called under self.lock)."""
        self._persist_rom_image(self.machine.cm, self.machine.cm_labels)

    def notify_clock(self) -> None:
        """Wake the backend clock thread (must be called while holding self.lock)."""
        self._wake.notify_all()

    def close(self) -> None:
        with self._wake:
            self._stop = True
            self._wake.notify_all()
        if self._clock_thread.is_alive():
            self._clock_thread.join(timeout=2.0)

    def _clock_loop(self) -> None:
        """Single authoritative backend clock advancing strictly on monotonic deadlines."""
        next_deadline: float | None = None
        last_mode: str | None = None
        while True:
            with self._wake:
                while not self._stop and not self.machine.running:
                    next_deadline = None
                    last_mode = None
                    self._wake.wait()
                if self._stop:
                    return
                mode = self.machine.freq_mode
                wait_s, batch = {
                    "low": (0.50, 1),     # ~2 Hz real-time
                    "med": (0.025, 16),   # ~640 Hz paced visual run
                    "high": (0.015, 64),  # ~4.2 kHz fast visual run
                }[mode]
                now = time.monotonic()
                if next_deadline is None or mode != last_mode:
                    next_deadline = now + wait_s
                    last_mode = mode
                remaining = next_deadline - now
                if remaining > 0:
                    self._wake.wait(timeout=remaining)
                    continue
                stepped = False
                for _ in range(batch):
                    if not self.machine.running:
                        break
                    self.machine.step_cycle()
                    stepped = True
                if stepped:
                    self.seq += 1
                next_deadline = (time.monotonic() + wait_s) if self.machine.running else None

    def snapshot(self, *, bump: bool = False) -> dict[str, Any]:
        """Must be called while holding self.lock."""
        if bump:
            self.seq += 1
        snap = self.machine.get_state()
        snap["state_seq"] = self.seq
        return snap


class TrainerHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that cleanly stops the backend clock thread on server_close()."""

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler],
                 trainer_state: TrainerServerState) -> None:
        self.trainer_state = trainer_state
        super().__init__(server_address, handler_cls)

    def server_close(self) -> None:
        try:
            self.trainer_state.close()
        finally:
            super().server_close()


def _patch_groups() -> list[dict[str, Any]]:
    return [
        {"group": "C板 MAR /Sd 分支输入（对应 C_TX1~TX7 水平）", "pins": list(reversed(MAR_INPUTS))},
        {"group": "B板 移位与链位输入（对应 B_TX3~TX8 / TX13 水平）", "pins": [*SHIFT_INPUTS, "TL-L-D"]},
        {"group": "A/B板 控制观测孔（高有效）", "pins": list(ACTIVE_HIGH_CONTROL_PINS)},
        {"group": "A/B板 总线三态门控（低有效）", "pins": list(ACTIVE_LOW_BUS_CONTROL_PINS)},
    ]


def _make_handler(state: TrainerServerState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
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
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header") from exc
            if length < 0:
                raise ValueError("Negative Content-Length header")
            if length > MAX_JSON_BODY_BYTES:
                raise _PayloadTooLargeError(f"Request body exceeds {MAX_JSON_BODY_BYTES} bytes")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw.decode("utf-8"))
            except UnicodeDecodeError as exc:
                raise ValueError("Invalid UTF-8 payload") from exc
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
                    self._send_json(state.snapshot(bump=False))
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
                with state.lock:
                    self._send_json({
                        "inputs": PATCH_JUMPERS,
                        "sources": state.machine.all_patch_sources(),
                        "groups": _patch_groups(),
                    })
                return

            if path == "/api/external":
                with state.lock:
                    m = state.machine
                    self._send_json({
                        "inputs": dict(m.external_inputs),
                        "gates": {gid: dict(cfg) for gid, cfg in m.external_gates.items()},
                        "bus_ports": {pid: dict(cfg) for pid, cfg in m.external_bus_ports.items()},
                        "valid_ops": list(VALID_GATE_OPS),
                        "sources": m.all_patch_sources(),
                    })
                return

            if path == "/api/scope/probes":
                with state.lock:
                    groups = get_probe_groups(state.machine)
                    probes = [p for grp in groups for p in grp["probes"]]
                self._send_json({"probes": probes, "groups": groups})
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
                    self._send_json({"error": "Invalid timebase parameter"}, status=400)
                    return
                with state.lock:
                    snapshot = deepcopy(state.machine)
                try:
                    data = sample_oscilloscope(
                        snapshot, ch1=ch1, ch2=ch2, timebase_ns_per_div=tb, _already_cloned=True,
                    )
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                    return
                self._send_json(data)
                return

            self._serve_static(path)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except _PayloadTooLargeError as exc:
                self._send_json({"error": str(exc)}, status=413)
                return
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
                        state.notify_clock()
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/sw_byte":
                        m.set_sw_byte(int(body["value"]))
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/switches/clear":
                        m.clear_switches()
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/patch":
                        m.set_patch(body["pin"], body["source"])
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/external":
                        action = str(body["action"])
                        if action == "set_input":
                            m.set_external_input(str(body["name"]), int(body["value"]))
                        elif action == "set_gate":
                            m.set_external_gate(str(body["id"]), str(body["op"]), body["inputs"])
                        elif action == "remove_gate":
                            m.remove_external_gate(str(body["id"]))
                        elif action == "set_bus_port":
                            m.set_external_bus_port(
                                str(body["id"]),
                                body["data"],
                                body["oe_source"],
                                active_low=body.get("active_low", True),
                            )
                        elif action == "remove_bus_port":
                            m.remove_external_bus_port(str(body["id"]))
                        else:
                            raise ValueError(f"Unknown external action: {action!r}")
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/jumper":
                        name = str(body["name"])
                        if "position" in body and body["position"] is not None:
                            m.set_jumper(name, str(body["position"]))
                        else:
                            m.toggle_jumper(name)
                        state.notify_clock()
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/board":
                        has_b = "b_board_connected" in body
                        has_c = "c_board_connected" in body
                        if not has_b and not has_c:
                            raise ValueError("Supply b_board_connected and/or c_board_connected")
                        if has_b and type(body["b_board_connected"]) is not bool:
                            raise ValueError("b_board_connected must be a boolean")
                        if has_c and type(body["c_board_connected"]) is not bool:
                            raise ValueError("c_board_connected must be a boolean")
                        if has_b:
                            m.set_b_board_connected(body["b_board_connected"])
                        if has_c:
                            m.set_c_board_connected(body["c_board_connected"])
                        state.notify_clock()
                        self._send_json(state.snapshot(bump=True))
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
                        state.notify_clock()
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/tick":
                        count = max(1, min(64, int(body.get("count", 1))))
                        for _ in range(count):
                            if not m.running:
                                break
                            m.step_cycle()
                        state.notify_clock()
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/run":
                        max_cycles = max(1, min(1000, int(body.get("max_cycles", 300))))
                        m.run_until_stop(max_cycles=max_cycles)
                        state.notify_clock()
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/preset":
                        exp = body["exp"]
                        if type(exp) is not int:
                            raise ValueError("exp must be an integer 1..6")
                        m.apply_experiment_preset(exp)
                        state.notify_clock()
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/ram/write":
                        if "values" in body:
                            start = int(body.get("start_addr", 0))
                            vals = [int(v) & 0xFF for v in body["values"]]
                            m.ram.load_bytes(start, vals)
                        else:
                            m.ram.write(int(body["addr"]), int(body["value"]))
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/ram/clear":
                        m.ram.clear()
                        self._send_json(state.snapshot(bump=True))
                        return

                    if path == "/api/cm/write":
                        if m.running:
                            self._send_json(
                                {"error": "CPU 正在连续运行，请先停机或按 CLR 清零后再改写 2816 控存"},
                                status=409,
                            )
                            return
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
                        cand_words = m.cm.copy()
                        cand_labels = m.cm_labels.copy()
                        cand_words[addr] = word & 0xFFFFFFFF
                        _set_rom_label(cand_labels, addr, label)
                        state.commit_cm_change(cand_words, cand_labels)
                        self._send_json({
                            "ok": True,
                            "addr": addr,
                            "word": word,
                            "hex": f"{word:08X}",
                            "state": state.snapshot(bump=True),
                        })
                        return

                    if path == "/api/cm/reset":
                        if m.running:
                            self._send_json(
                                {"error": "CPU 正在连续运行，请先停机或按 CLR 清零后再恢复 2816 控存"},
                                status=409,
                            )
                            return
                        cand_words, cand_labels = build_factory_microprogram()
                        state.commit_cm_change(cand_words, cand_labels)
                        self._send_json({"ok": True, "state": state.snapshot(bump=True)})
                        return

                    if path == "/api/cm/import":
                        if m.running:
                            self._send_json(
                                {"error": "CPU 正在连续运行，请先停机或按 CLR 清零后再导入 2816 控存"},
                                status=409,
                            )
                            return
                        cand_words, cand_labels, imported = _prepare_import_rom(m, body)
                        state.commit_cm_change(cand_words, cand_labels)
                        self._send_json({
                            "ok": True,
                            "imported": imported,
                            "state": state.snapshot(bump=True),
                        })
                        return

                    if path == "/api/reset":
                        m.power_reset()
                        state.notify_clock()
                        self._send_json(state.snapshot(bump=True))
                        return

                self._send_json({"error": f"Unknown endpoint: {path}"}, status=404)
            except (KeyError, TypeError, ValueError) as exc:
                self._send_json({"error": str(exc)}, status=400)
            except OSError as exc:
                self._send_json({"error": f"2816 EEPROM 写盘失败，原控存内容未改动: {exc}"}, status=500)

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


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    eeprom_path: Any = _UNSET,
) -> tuple[TrainerHTTPServer, int]:
    bind_port = 0 if port == 0 else find_free_port(host, port)
    state = TrainerServerState(eeprom_path=eeprom_path)
    httpd = TrainerHTTPServer((host, bind_port), _make_handler(state), state)
    return httpd, int(httpd.server_port)
