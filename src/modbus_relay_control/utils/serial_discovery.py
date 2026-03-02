"""Serial port discovery helpers."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List

import serial.tools.list_ports

from modbus_relay_control.relay_core import Result

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SerialPortInfo:
    """Immutable serial port information."""

    device: str
    description: str
    is_candidate: bool


def discover_serial_ports() -> List[SerialPortInfo]:
    """
    Discover all serial ports on the system.

    Pure function over I/O - returns immutable data.
    """
    ports = list(serial.tools.list_ports.comports())
    candidate_terms = ("usb", "serial", "uart", "ch340", "ftdi", "rs485")

    return [
        SerialPortInfo(
            device=p.device,
            description=p.description or "Unknown",
            is_candidate=any(
                term in (p.description or "").lower() for term in candidate_terms
            ),
        )
        for p in ports
    ]


def find_rs485_candidates(ports: List[SerialPortInfo]) -> List[SerialPortInfo]:
    """
    Filter ports to RS-485 adapter candidates.

    Pure function: filters without side effects.
    """
    return [p for p in ports if p.is_candidate]


def auto_select_port(ports: List[SerialPortInfo]) -> Result[str]:
    """
    Automatically select a port if exactly one candidate exists.

    Returns Result with port device or error if ambiguous/none.
    """
    candidates = find_rs485_candidates(ports)
    num_candidates = len(candidates)

    if num_candidates == 0:
        return Result.err("No RS-485 adapter candidates found")
    elif num_candidates == 1:
        return Result.ok(candidates[0].device)
    else:
        devices = [p.device for p in candidates]
        return Result.err(f"Multiple candidates: {', '.join(devices)}")


def format_port_list(ports: List[SerialPortInfo]) -> str:
    """Format port list for display (pure string builder)."""
    lines = []
    for port in ports:
        marker = "→" if port.is_candidate else " "
        lines.append(f"{marker} {port.device}: {port.description}")
    return "\n".join(lines)
