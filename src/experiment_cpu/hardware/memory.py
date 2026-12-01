"""256x8 Static RAM (two MSM2114L-2RS 1Kx4 chips with A9=A8=0)."""

from __future__ import annotations


class MainMemory:
    """Two M2114 (U16 high nibble, U17 low nibble) forming 256 x 8-bit SRAM."""

    SIZE = 256

    def __init__(self) -> None:
        self.data: bytearray = bytearray(self.SIZE)
        self.last_written_addr: int | None = None
        self.last_read_addr: int | None = None

    def read(self, addr: int) -> int:
        idx = addr & 0xFF
        self.last_read_addr = idx
        return self.data[idx]

    def write(self, addr: int, value: int) -> None:
        idx = addr & 0xFF
        self.data[idx] = value & 0xFF
        self.last_written_addr = idx

    def clear(self) -> None:
        for i in range(self.SIZE):
            self.data[i] = 0
        self.last_written_addr = None
        self.last_read_addr = None

    def load_bytes(self, start_addr: int, values: list[int]) -> None:
        for offset, val in enumerate(values):
            self.data[(start_addr + offset) & 0xFF] = val & 0xFF

    def snapshot(self) -> list[int]:
        return list(self.data)
