"""256x8 Static RAM (two MSM2114L-2RS 1Kx4 chips with A9=A8=0) with 4-value unknown bit tracking."""

from __future__ import annotations

from collections.abc import Iterator

from .logic4 import merge_4val


class MainMemory:
    """Two M2114 (U16 high nibble, U17 low nibble) forming 256 x 8-bit SRAM."""

    SIZE = 256

    def __init__(self) -> None:
        self.data: bytearray = bytearray(self.SIZE)
        self.x_mask: bytearray = bytearray(self.SIZE)
        self.last_written_addr: int | None = None
        self.last_read_addr: int | None = None

    def read(self, addr: int) -> int:
        idx = addr & 0xFF
        self.last_read_addr = idx
        return self.data[idx]

    def read_4val(self, addr: int, *, record: bool = False) -> tuple[int, int]:
        idx = addr & 0xFF
        if record:
            self.last_read_addr = idx
        return self.data[idx], self.x_mask[idx]

    def write(self, addr: int, value: int, x_mask: int = 0) -> None:
        idx = addr & 0xFF
        xm = x_mask & 0xFF
        self.data[idx] = value & (~xm) & 0xFF
        self.x_mask[idx] = xm
        self.last_written_addr = idx

    def _candidate_addresses(self, addr: int, addr_x: int) -> Iterator[int]:
        base = addr & ~addr_x & 0xFF
        if not addr_x:
            yield base
            return
        for candidate in range(self.SIZE):
            if candidate & ~addr_x == base:
                yield candidate

    def read_bus(self, addr: int, addr_x: int) -> tuple[int, int, int | None]:
        if not addr_x:
            return (*self.read_4val(addr), addr & 0xFF)
        candidates = self._candidate_addresses(addr, addr_x)
        value, unknown = self.read_4val(next(candidates))
        for candidate in candidates:
            value, unknown = merge_4val(value, unknown, *self.read_4val(candidate))
            if unknown == 0xFF:
                break
        return value, unknown, None

    def write_bus(
        self, addr: int, addr_x: int, value: int, data_x: int,
        optional: bool, before: dict[int, tuple[int, int]],
    ) -> None:
        """Apply a level-sensitive write, including the hold outcome for possible destinations."""
        if not addr_x and not optional:
            self.write(addr, value, data_x)
            return
        for candidate in self._candidate_addresses(addr, addr_x):
            if candidate not in before:
                before[candidate] = self.read_4val(candidate)
            merged, unknown = merge_4val(*before[candidate], value, data_x)
            self.write(candidate, merged, unknown)
        self.last_written_addr = None if addr_x else addr & 0xFF

    def clear(self) -> None:
        for i in range(self.SIZE):
            self.data[i] = 0
            self.x_mask[i] = 0
        self.last_written_addr = None
        self.last_read_addr = None

    def load_bytes(self, start_addr: int, values: list[int]) -> None:
        for offset, val in enumerate(values):
            idx = (start_addr + offset) & 0xFF
            self.data[idx] = val & 0xFF
            self.x_mask[idx] = 0

    def snapshot(self) -> list[int]:
        return list(self.data)

    def snapshot_x(self) -> list[int]:
        return list(self.x_mask)
