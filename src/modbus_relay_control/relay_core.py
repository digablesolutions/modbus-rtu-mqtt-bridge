"""Core domain models and pure helper functions for relay control."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from enum import Enum, auto
from typing import (
    Callable,
    Dict,
    Generic,
    List,
    Optional,
    Protocol,
    Sequence,
    Tuple,
    TypeVar,
    Union,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")
U = TypeVar("U")


class ResultStatus(Enum):
    """Status of an operation result."""

    OK = auto()
    ERROR = auto()


@dataclass(frozen=True)
class Result(Generic[T]):
    """
    Immutable Result type for functional error handling.

    Use instead of exceptions for expected failures (timeouts, invalid input).
    Inspired by Rust's Result<T, E>.
    """

    status: ResultStatus
    value: Optional[T] = None
    error: Optional[str] = None

    @classmethod
    def ok(cls, value: T) -> Result[T]:
        """Create a successful result."""
        return cls(status=ResultStatus.OK, value=value)

    @classmethod
    def err(cls, error: str) -> Result[T]:
        """Create an error result."""
        return cls(status=ResultStatus.ERROR, error=error)

    @property
    def is_ok(self) -> bool:
        return self.status == ResultStatus.OK

    @property
    def is_err(self) -> bool:
        return self.status == ResultStatus.ERROR

    def unwrap(self) -> T:
        """Get value or raise if error. Use sparingly at boundaries."""
        if self.is_ok and self.value is not None:
            return self.value
        raise ValueError(f"Unwrap called on error result: {self.error}")

    def unwrap_or(self, default: T) -> T:
        """Get value or return default if error."""
        if self.is_ok and self.value is not None:
            return self.value
        return default

    def map(self, fn: Callable[[T], U]) -> Result[U]:
        """Apply function to value if Ok, propagate error otherwise."""
        if self.is_ok and self.value is not None:
            return Result.ok(fn(self.value))
        return Result.err(self.error or "Unknown error")


class RelayState(Enum):
    """Relay state enum for type safety."""

    OFF = False
    ON = True

    @classmethod
    def from_bool(cls, value: bool) -> RelayState:
        return cls.ON if value else cls.OFF

    def __bool__(self) -> bool:
        return bool(self.value)


@dataclass(frozen=True)
class RelayChannel:
    """
    Immutable relay channel definition.

    Attributes:
        id: Unique identifier (e.g., "fan", "green_led", "buzzer")
        coil_address: Modbus coil address (0-based)
        label: Human-readable label
        channel_number: 1-based channel number (for Waveshare commands)
    """

    id: str
    coil_address: int
    label: str

    @property
    def channel_number(self) -> int:
        """1-based channel number for Waveshare extended commands."""
        return self.coil_address + 1


@dataclass(frozen=True)
class RelayBoard:
    """
    Immutable relay board configuration.

    Defines the complete channel layout for a relay board.
    """

    channels: Tuple[RelayChannel, ...]
    name: str = "Waveshare Modbus RTU Relay"
    total_channels: int = 8

    def get_channel(self, channel_id: str) -> Optional[RelayChannel]:
        """Get channel by ID (pure lookup, no side effects)."""
        for ch in self.channels:
            if ch.id == channel_id:
                return ch
        return None

    def get_channel_ids(self) -> Tuple[str, ...]:
        """Get all channel IDs."""
        return tuple(ch.id for ch in self.channels)


@dataclass(frozen=True)
class ModbusConfig:
    """
    Immutable Modbus connection configuration.

    All connection parameters in one place for easy serialization/loading.
    """

    port: str
    baudrate: int = 9600
    slave_id: int = 1
    parity: str = "N"
    stopbits: int = 1
    bytesize: int = 8
    timeout_seconds: float = 1.0


@dataclass(frozen=True)
class DeviceInfo:
    """Immutable device information read from the relay board."""

    firmware_version: str
    firmware_raw: int
    device_address: int
    slave_id: int
    baudrate: int


@dataclass(frozen=True)
class RelayStatus:
    """Immutable snapshot of relay states."""

    states: Tuple[Tuple[str, RelayState], ...]
    timestamp_ms: int

    def get_state(self, channel_id: str) -> Optional[RelayState]:
        """Get state for a specific channel."""
        for cid, state in self.states:
            if cid == channel_id:
                return state
        return None

    def as_dict(self) -> Dict[str, bool]:
        """Convert to simple dict for JSON serialization."""
        return {cid: bool(state) for cid, state in self.states}


@dataclass(frozen=True)
class SetRelayCommand:
    """Command to set a single relay state."""

    channel_id: str
    state: RelayState


@dataclass(frozen=True)
class SetMultipleRelaysCommand:
    """Command to set multiple relays atomically."""

    channel_states: Tuple[Tuple[str, RelayState], ...]


@dataclass(frozen=True)
class BlinkCommand:
    """Command to blink a relay (software-based)."""

    channel_id: str
    on_duration_ms: int
    count: int = 1


RelayCommand = Union[SetRelayCommand, SetMultipleRelaysCommand, BlinkCommand]


class ModbusClientProtocol(Protocol):
    """
    Protocol for Modbus client abstraction.

    Allows testing with mock clients and swapping implementations.
    """

    def write_coil(
        self, address: int, value: bool, *, device_id: int
    ) -> Result[None]: ...

    def write_coils(
        self, address: int, values: Sequence[bool], *, device_id: int
    ) -> Result[None]: ...

    def read_coils(
        self, address: int, *, count: int, device_id: int
    ) -> Result[List[bool]]: ...

    def read_holding_registers(
        self, address: int, *, count: int, device_id: int
    ) -> Result[List[int]]: ...

    def write_register(
        self, address: int, value: int, *, device_id: int
    ) -> Result[None]: ...


def build_coil_values(
    board: RelayBoard, channel_states: Tuple[Tuple[str, RelayState], ...]
) -> List[bool]:
    """
    Build a list of coil values for write_coils command.

    Pure function: no side effects, deterministic output.
    """
    values = [False] * board.total_channels
    for channel_id, state in channel_states:
        channel = board.get_channel(channel_id)
        if channel is not None:
            values[channel.coil_address] = bool(state)
    return values


def parse_firmware_version(raw: int) -> str:
    """
    Parse raw firmware version integer to string.

    Pure function: e.g., 200 -> "V2.00", 312 -> "V3.12"
    """
    major = raw // 100
    minor = raw % 100
    return f"V{major}.{minor:02d}"


def create_relay_status(
    board: RelayBoard, coil_states: List[bool], timestamp_ms: int
) -> RelayStatus:
    """
    Create immutable RelayStatus from raw coil states.

    Pure function: transforms raw data to domain model.
    """
    states: List[Tuple[str, RelayState]] = []
    for ch in board.channels:
        if ch.coil_address < len(coil_states):
            state = RelayState.from_bool(coil_states[ch.coil_address])
            states.append((ch.id, state))
    return RelayStatus(states=tuple(states), timestamp_ms=timestamp_ms)


def create_default_board() -> RelayBoard:
    """Create the default relay board configuration."""
    return RelayBoard(
        channels=(
            RelayChannel(id="fan", coil_address=0, label="Fan (CH1)"),
            RelayChannel(
                id="green_led",
                coil_address=1,
                label="Green LED (CH2)",
            ),
            RelayChannel(id="buzzer", coil_address=2, label="Buzzer (CH3)"),
            RelayChannel(id="red_led", coil_address=3, label="Red LED (CH4)"),
            RelayChannel(id="alarm", coil_address=4, label="Alarm (CH5)"),
            RelayChannel(id="pir_gate", coil_address=7, label="PIR Gate (CH8)"),
        ),
        name="Waveshare 8CH Modbus RTU Relay",
        total_channels=8,
    )


def create_config_from_env() -> ModbusConfig:
    """
    Create ModbusConfig from environment variables.

    Falls back to sensible defaults if not set.
    """
    return ModbusConfig(
        port=os.environ.get("MODBUS_PORT", ""),
        baudrate=int(os.environ.get("MODBUS_BAUDRATE", "9600")),
        slave_id=int(os.environ.get("MODBUS_SLAVE_ID", "1")),
        timeout_seconds=float(os.environ.get("MODBUS_TIMEOUT", "1.0")),
    )
