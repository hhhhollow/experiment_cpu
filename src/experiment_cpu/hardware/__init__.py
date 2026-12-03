"""Hardware simulation package for the 3-board Computer Organization Trainer."""

from .alu import alu_8bit, alu_8bit_4val, alu_4bit_74ls181, ALU_OPS_TABLE
from .logic4 import VALID_GATE_OPS
from .memory import MainMemory
from .microcode import (
    MicroInstruction,
    build_factory_microprogram,
    decode_microinstruction,
    encode_microinstruction,
)
from .machine import TrainerMachine, read_signal_4val
from .oscilloscope import PROBE_GROUPS, VALID_PROBES, get_probe_groups, sample_oscilloscope

__all__ = [
    "alu_4bit_74ls181",
    "alu_8bit",
    "alu_8bit_4val",
    "ALU_OPS_TABLE",
    "VALID_GATE_OPS",
    "MainMemory",
    "MicroInstruction",
    "build_factory_microprogram",
    "decode_microinstruction",
    "encode_microinstruction",
    "TrainerMachine",
    "read_signal_4val",
    "PROBE_GROUPS",
    "VALID_PROBES",
    "get_probe_groups",
    "sample_oscilloscope",
]
