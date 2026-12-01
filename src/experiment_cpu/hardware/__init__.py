"""Hardware simulation package for the 3-board Computer Organization Trainer."""

from .alu import alu_8bit, alu_4bit_74ls181, ALU_OPS_TABLE
from .memory import MainMemory
from .microcode import (
    MicroInstruction,
    build_factory_microprogram,
    decode_microinstruction,
    encode_microinstruction,
)
from .machine import TrainerMachine
from .oscilloscope import sample_oscilloscope

__all__ = [
    "alu_4bit_74ls181",
    "alu_8bit",
    "ALU_OPS_TABLE",
    "MainMemory",
    "MicroInstruction",
    "build_factory_microprogram",
    "decode_microinstruction",
    "encode_microinstruction",
    "TrainerMachine",
    "sample_oscilloscope",
]
