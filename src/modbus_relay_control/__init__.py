"""Modbus RTU Relay Control Library.

A functional, production-ready Python library for controlling Waveshare Modbus RTU relay boards.
"""

__version__ = "0.2.0"

from modbus_relay_control.modbus_adapter import (
    PyModbusAdapter,
    RelayController,
    connect_relay_controller,
)
from modbus_relay_control.relay_core import ModbusConfig, RelayState, Result

__all__ = [
    "__version__",
    "RelayState",
    "ModbusConfig",
    "Result",
    "PyModbusAdapter",
    "RelayController",
    "connect_relay_controller",
]
