"""Modbus adapter and high-level relay controller."""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Generator, List, Optional, Sequence

from pymodbus.client import ModbusSerialClient

from modbus_relay_control.relay_core import (
    DeviceInfo,
    ModbusConfig,
    RelayBoard,
    RelayState,
    RelayStatus,
    Result,
    create_relay_status,
    parse_firmware_version,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WaveshareRegisters:
    """Waveshare Modbus RTU Relay register addresses."""

    # Special coil addresses
    ALL_RELAYS: int = 0x00FF  # Write to control all relays at once

    # Holding registers (read with function 0x03)
    SOFTWARE_VERSION: int = 0x8000
    DEVICE_ADDRESS: int = 0x4000

    # Flash command registers (V3+ only)
    FLASH_ON_BASE: int = 0x0200  # + channel (1-based)
    FLASH_OFF_BASE: int = 0x0400  # + channel (1-based)


WAVESHARE = WaveshareRegisters()


class PyModbusAdapter:
    """
    Adapter wrapping pymodbus client with Result-based API.

    Implements functional error handling - operations return Result
    instead of raising exceptions for expected failures.
    """

    def __init__(self, config: ModbusConfig) -> None:
        self._config = config
        self._connected = False
        self._client = ModbusSerialClient(
            port=config.port,
            baudrate=config.baudrate,
            parity=config.parity,
            stopbits=config.stopbits,
            bytesize=config.bytesize,
            timeout=config.timeout_seconds,
        )

    @property
    def config(self) -> ModbusConfig:
        return self._config

    @property
    def is_connected(self) -> bool:
        return self._connected

    def connect(self) -> Result[None]:
        """Establish connection to the Modbus device."""
        try:
            if self._client.connect():
                self._connected = True
                logger.info(
                    "Connected to %s at %d baud",
                    self._config.port,
                    self._config.baudrate,
                )
                return Result.ok(None)
            return Result.err(f"Failed to connect to {self._config.port}")
        except Exception as e:
            logger.exception("Connection error")
            return Result.err(f"Connection error: {e}")

    def disconnect(self) -> None:
        """Close connection to the Modbus device."""
        if self._connected:
            self._client.close()
            self._connected = False
            logger.info("Disconnected from %s", self._config.port)

    def _slave_kwargs(self, device_id: Optional[int] = None) -> dict:
        """Build slave/device_id keyword args compatible with
        pymodbus 3.x versions.

        pymodbus naming changed over versions:
        - 3.0-3.5: 'unit'
        - 3.6-3.10: 'slave'
        - 3.11+: 'device_id'

        We detect which one works on first call and cache it.
        """
        slave_id = device_id if device_id is not None else self._config.slave_id

        # Cache the working parameter name after first successful detection
        if not hasattr(self, "_slave_param"):
            # Try to detect which parameter name this pymodbus version uses
            import inspect

            try:
                sig = inspect.signature(self._client.write_coil)
                params = list(sig.parameters.keys())
                if "device_id" in params:
                    self._slave_param = "device_id"
                elif "slave" in params:
                    self._slave_param = "slave"
                else:
                    self._slave_param = "unit"
            except Exception:
                self._slave_param = "device_id"  # default to newest

        return {self._slave_param: slave_id}

    def write_coil(
        self, address: int, value: bool, *, device_id: Optional[int] = None
    ) -> Result[None]:
        """Write a single coil."""
        kwargs = self._slave_kwargs(device_id)

        try:
            rr = self._client.write_coil(address, value, **kwargs)
            if rr is None or (hasattr(rr, "isError") and rr.isError()):
                return Result.err(f"Write coil failed at 0x{address:04X}")
            return Result.ok(None)
        except Exception as e:
            logger.debug("write_coil exception: %s", e)
            return Result.err(str(e))

    def write_coils(
        self,
        address: int,
        values: Sequence[bool],
        *,
        device_id: Optional[int] = None,
    ) -> Result[None]:
        """Write multiple coils (function 0x0F)."""
        kwargs = self._slave_kwargs(device_id)
        try:
            rr = self._client.write_coils(address, list(values), **kwargs)
            if rr is None or (hasattr(rr, "isError") and rr.isError()):
                return Result.err(f"Write coils failed at 0x{address:04X}")
            return Result.ok(None)
        except Exception as e:
            logger.debug("write_coils exception: %s", e)
            return Result.err(str(e))

    def read_coils(
        self, address: int, *, count: int, device_id: Optional[int] = None
    ) -> Result[List[bool]]:
        """Read coils and return list of booleans."""
        kwargs = self._slave_kwargs(device_id)
        try:
            rr = self._client.read_coils(address, count=count, **kwargs)
            if rr is None or (hasattr(rr, "isError") and rr.isError()):
                return Result.err(f"Read coils failed at 0x{address:04X}")

            bits = getattr(rr, "bits", None)
            if bits is None:
                return Result.err("No bits in response")

            return Result.ok([bool(b) for b in list(bits)[:count]])
        except Exception as e:
            logger.debug("read_coils exception: %s", e)
            return Result.err(str(e))

    def read_holding_registers(
        self, address: int, *, count: int = 1, device_id: Optional[int] = None
    ) -> Result[List[int]]:
        """Read holding registers."""
        kwargs = self._slave_kwargs(device_id)
        try:
            rr = self._client.read_holding_registers(
                address,
                count=count,
                **kwargs,
            )
            if rr is None or (hasattr(rr, "isError") and rr.isError()):
                return Result.err(f"Read registers failed at 0x{address:04X}")

            regs = getattr(rr, "registers", None)
            if regs is None:
                return Result.err("No registers in response")

            return Result.ok(list(regs)[:count])
        except Exception as e:
            logger.debug("read_holding_registers exception: %s", e)
            return Result.err(str(e))

    def write_register(
        self, address: int, value: int, *, device_id: Optional[int] = None
    ) -> Result[None]:
        """Write a single holding register (function 0x06)."""
        kwargs = self._slave_kwargs(device_id)
        try:
            rr = self._client.write_register(address, value, **kwargs)
            if rr is None or (hasattr(rr, "isError") and rr.isError()):
                return Result.err(f"Write register failed at 0x{address:04X}")
            return Result.ok(None)
        except Exception as e:
            logger.debug("write_register exception: %s", e)
            return Result.err(str(e))


class RelayController:
    """
    High-level relay controller with business logic.

    Composes ModbusAdapter operations into domain-specific actions.
    Keeps side effects (I/O) at the boundary.
    """

    def __init__(self, adapter: PyModbusAdapter, board: RelayBoard) -> None:
        self._adapter = adapter
        self._board = board

    @property
    def board(self) -> RelayBoard:
        return self._board

    @property
    def adapter(self) -> PyModbusAdapter:
        return self._adapter

    def set_relay(self, channel_id: str, state: RelayState) -> Result[None]:
        """Set a single relay to the specified state."""
        channel = self._board.get_channel(channel_id)
        if channel is None:
            return Result.err(f"Unknown channel: {channel_id}")

        result = self._adapter.write_coil(channel.coil_address, bool(state))
        if result.is_ok:
            logger.info(
                "Set %s (%s) to %s",
                channel_id,
                channel.label,
                state.name,
            )
        return result

    def turn_on(self, channel_id: str) -> Result[None]:
        """Turn a relay ON."""
        return self.set_relay(channel_id, RelayState.ON)

    def turn_off(self, channel_id: str) -> Result[None]:
        """Turn a relay OFF."""
        return self.set_relay(channel_id, RelayState.OFF)

    def set_multiple(self, channel_states: tuple) -> Result[None]:
        """Set multiple relays atomically using function 0x0F."""
        from modbus_relay_control.relay_core import build_coil_values

        values = build_coil_values(self._board, channel_states)
        result = self._adapter.write_coils(0, values)
        if result.is_ok:
            for cid, state in channel_states:
                logger.info("Set %s to %s", cid, state.name)
        return result

    def all_off(self) -> Result[None]:
        """Turn all relays OFF using Waveshare broadcast address."""
        result = self._adapter.write_coil(WAVESHARE.ALL_RELAYS, False)
        if result.is_ok:
            logger.info("All relays OFF")
        return result

    def all_on(self) -> Result[None]:
        """Turn all relays ON using Waveshare broadcast address."""
        result = self._adapter.write_coil(WAVESHARE.ALL_RELAYS, True)
        if result.is_ok:
            logger.info("All relays ON")
        return result

    def read_status(self) -> Result[RelayStatus]:
        """Read current state of all relays."""
        result = self._adapter.read_coils(0, count=self._board.total_channels)
        if result.is_err:
            return Result.err(result.error or "Read failed")

        coil_states = result.unwrap()
        timestamp = int(time.time() * 1000)
        return Result.ok(create_relay_status(self._board, coil_states, timestamp))

    def read_device_info(self) -> Result[DeviceInfo]:
        """Read device information (firmware, address)."""
        version_result = self._adapter.read_holding_registers(
            WAVESHARE.SOFTWARE_VERSION, count=1
        )
        addr_result = self._adapter.read_holding_registers(
            WAVESHARE.DEVICE_ADDRESS, count=1
        )

        # We can still return partial info if one fails
        firmware_raw = version_result.unwrap()[0] if version_result.is_ok else 0
        device_addr = (
            addr_result.unwrap()[0]
            if addr_result.is_ok
            else self._adapter.config.slave_id
        )

        return Result.ok(
            DeviceInfo(
                firmware_version=parse_firmware_version(firmware_raw),
                firmware_raw=firmware_raw,
                device_address=device_addr,
                slave_id=self._adapter.config.slave_id,
                baudrate=self._adapter.config.baudrate,
            )
        )

    def blink(
        self, channel_id: str, on_duration_ms: int, count: int = 1
    ) -> Result[None]:
        """
        Blink a relay ON/OFF (software-based timing).

        Note: This has side effects (time.sleep) - keep at boundary.
        """
        for i in range(count):
            on_result = self.turn_on(channel_id)
            if on_result.is_err:
                return on_result

            time.sleep(on_duration_ms / 1000.0)

            off_result = self.turn_off(channel_id)
            if off_result.is_err:
                return off_result

            if i < count - 1:
                time.sleep(on_duration_ms / 1000.0)

        return Result.ok(None)

    def hardware_flash(self, channel_id: str, delay_100ms: int) -> Result[None]:
        """
        Try hardware flash command (V3+ firmware only).

        Returns error if not supported (V2 firmware).
        """
        channel = self._board.get_channel(channel_id)
        if channel is None:
            return Result.err(f"Unknown channel: {channel_id}")

        ch_num = channel.channel_number

        # Try known flash register addresses
        addresses = [
            WAVESHARE.FLASH_ON_BASE + ch_num,  # V3: 0x0200+ch
            0x0300 + ch_num,  # V2 alternate
            # coil-based
            WAVESHARE.FLASH_ON_BASE + channel.coil_address,
        ]

        for addr in addresses:
            result = self._adapter.write_register(addr, delay_100ms)
            if result.is_ok:
                logger.info("Hardware flash sent to %s", channel_id)
                return result

        return Result.err("Hardware flash not supported (V2 firmware?)")


@contextmanager
def connect_relay_controller(
    config: ModbusConfig, board: RelayBoard
) -> Generator[RelayController, None, None]:
    """Create and connect a relay controller for a context block."""
    adapter = PyModbusAdapter(config)
    result = adapter.connect()

    if result.is_err:
        raise ConnectionError(result.error)

    controller = RelayController(adapter, board)
    try:
        yield controller
    finally:
        adapter.disconnect()
