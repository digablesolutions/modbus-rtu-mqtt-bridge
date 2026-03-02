#!/usr/bin/env python3
"""
Interactive CLI for testing and controlling relay channels.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Dict, Optional, Tuple

from modbus_relay_control.modbus_adapter import (
    RelayController,
    connect_relay_controller,
)
from modbus_relay_control.relay_core import (
    DeviceInfo,
    ModbusConfig,
    RelayState,
    RelayStatus,
    Result,
    create_default_board,
)
from modbus_relay_control.utils.serial_discovery import (
    auto_select_port,
    discover_serial_ports,
    find_rs485_candidates,
    format_port_list,
)


def setup_logging(verbose: bool = False) -> None:
    """Configure logging for CLI usage."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def print_success(message: str) -> None:
    """Print success message with checkmark."""
    print(f"[✓] {message}")


def print_error(message: str) -> None:
    """Print error message with warning."""
    print(f"[!] {message}")


def print_info(message: str) -> None:
    """Print informational message."""
    print(f"[...] {message}")


def print_result(result: Result, success_msg: str) -> None:
    """Print based on Result status."""
    if result.is_ok:
        print_success(success_msg)
    else:
        print_error(result.error or "Unknown error")


@dataclass(frozen=True)
class MenuAction:
    """Immutable menu action definition."""

    key: str
    description: str
    # Note: Can't use frozen=True with Callable stored, using workaround
    handler: Callable[[], None]

    def __hash__(self) -> int:
        return hash((self.key, self.description))


def _create_set_relay_action(
    ctrl: RelayController, channel_id: str, state: RelayState
) -> Callable[[], None]:
    """Create a relay set action (curried function)."""

    def action() -> None:
        channel = ctrl.board.get_channel(channel_id)
        label = channel.label if channel else channel_id
        result = ctrl.set_relay(channel_id, state)
        print_result(result, f"{label} is now {state.name}")

    return action


def _create_cycle_relay_action(
    ctrl: RelayController, channel_id: str
) -> Callable[[], None]:
    """Create a relay cycle action."""

    def action() -> None:
        channel = ctrl.board.get_channel(channel_id)
        label = channel.label if channel else channel_id
        print_info(f"Cycling {label}... Press Ctrl+C to stop.")
        try:
            while True:
                ctrl.turn_on(channel_id)
                print("  ON")
                time.sleep(2.0)
                ctrl.turn_off(channel_id)
                print("  OFF")
                time.sleep(2.0)
        except KeyboardInterrupt:
            print("\n  Cycle stopped.")

    return action


def _create_all_relays_actions(ctrl: RelayController) -> tuple:
    """Create all-relay control actions."""

    def all_off_action() -> None:
        result = ctrl.all_off()
        print_result(result, "All relays OFF")

    def all_on_action() -> None:
        result = ctrl.all_on()
        print_result(result, "All relays ON")

    def cycle_all_action() -> None:
        print_info("Cycling ALL relays... Press Ctrl+C to stop.")
        try:
            while True:
                ctrl.all_on()
                print("  ALL ON")
                time.sleep(2.0)
                ctrl.all_off()
                print("  ALL OFF")
                time.sleep(2.0)
        except KeyboardInterrupt:
            print("\n  Cycle stopped.")

    def chase_action() -> None:
        channels = ctrl.board.get_channel_ids()
        print_info("Chase test... Press Ctrl+C to stop.")
        try:
            while True:
                for ch_id in channels:
                    ctrl.all_off()
                    ctrl.turn_on(ch_id)
                    time.sleep(0.5)
        except KeyboardInterrupt:
            print("\n  Chase stopped.")

    return (all_off_action, all_on_action, cycle_all_action, chase_action)


def print_status_once(ctrl: RelayController) -> bool:
    """Read and print all relay states; return True on success."""

    print_info("Reading relay status...")
    result = ctrl.read_status()
    if result.is_err:
        print_error(f"Failed to read status: {result.error}")
        return False

    status: RelayStatus = result.unwrap()
    for channel_id, state in status.states:
        channel = ctrl.board.get_channel(channel_id)
        label = channel.label if channel else channel_id
        print(f"  {label}: {state.name}")
    return True


def _create_status_actions(ctrl: RelayController) -> tuple:
    """Create status and info actions."""

    def status_action() -> None:
        print_status_once(ctrl)

    def device_info_action() -> None:
        print_info("Reading device info...")
        result = ctrl.read_device_info()
        if result.is_err:
            print_error(f"Failed: {result.error}")
            return

        info: DeviceInfo = result.unwrap()
        print(f"  Firmware: {info.firmware_version} (raw: 0x{info.firmware_raw:04X})")
        print(f"  Device Address: {info.device_address}")
        print(f"  Slave ID: {info.slave_id}")
        print(f"  Baud Rate: {info.baudrate}")

    return (status_action, device_info_action)


def _create_multi_relay_actions(ctrl: RelayController) -> tuple:
    """Create multi-relay control actions."""

    def fan_led_on_action() -> None:
        result = ctrl.set_multiple(
            (
                ("fan", RelayState.ON),
                ("green_led", RelayState.ON),
                ("buzzer", RelayState.OFF),
                ("red_led", RelayState.OFF),
            )
        )
        print_result(result, "Fan + Green LED ON (Buzzer OFF)")

    def fan_led_off_action() -> None:
        result = ctrl.set_multiple(
            (
                ("fan", RelayState.OFF),
                ("green_led", RelayState.OFF),
                ("buzzer", RelayState.OFF),
                ("red_led", RelayState.OFF),
            )
        )
        print_result(result, "Fan + Green LED OFF")

    return (fan_led_on_action, fan_led_off_action)


def _create_special_actions(ctrl: RelayController) -> tuple:
    """Create special effects and test actions."""

    def blink_led_action() -> None:
        print_info("Blinking Green LED (500ms)...")
        result = ctrl.blink("green_led", on_duration_ms=500, count=1)
        print_result(result, "Green LED blink done")

    def beep_buzzer_action() -> None:
        print_info("Beeping buzzer (300ms)...")
        result = ctrl.blink("buzzer", on_duration_ms=300, count=1)
        print_result(result, "Buzzer beep done")

    def hardware_flash_action() -> None:
        print_info("Trying hardware flash (Green LED, 500ms)...")
        result = ctrl.hardware_flash("green_led", delay_100ms=5)
        if result.is_ok:
            print_success("Hardware flash sent!")
        else:
            print_error(f"Hardware flash failed: {result.error}")
            print_info("Falling back to software blink...")
            ctrl.blink("green_led", on_duration_ms=500, count=1)
            print_success("Software blink done")

    return (blink_led_action, beep_buzzer_action, hardware_flash_action)


def _create_pir_logger_action(ctrl: RelayController) -> Callable[[], None]:
    """Create PIR session logger action with polling and duration tracking."""

    def pir_logger_action() -> None:
        print_info("PIR Session Logger started (polling every 200ms)")
        print_info("Press Ctrl+C to stop logging")
        print()

        session_active = False
        start_time: float = 0.0
        poll_interval = 0.2  # 200ms for responsive tracking
        first_read = True

        try:
            while True:
                result = ctrl.read_status()
                if result.is_err:
                    print_error(f"Status read failed: {result.error}")
                    time.sleep(poll_interval)
                    continue

                status: RelayStatus = result.unwrap()
                # Find pir_gate state
                pir_state = None
                for channel_id, state in status.states:
                    if channel_id == "pir_gate":
                        pir_state = state
                        break

                if pir_state is None:
                    print_error("PIR Gate (CH8) not found in status")
                    break

                # Track state transitions
                is_on = pir_state == RelayState.ON

                # On first read, report current state
                if first_read:
                    first_read = False
                    ts = datetime.now().strftime("%H:%M:%S")
                    if is_on:
                        session_active = True
                        start_time = time.time()
                        print_success(f"[{ts}] PIR Gate is ON - Tracking session...")
                    else:
                        print_info(
                            f"[{ts}] PIR Gate is OFF - Waiting for activation..."
                        )

                elif is_on and not session_active:
                    # Session started (OFF -> ON)
                    session_active = True
                    start_time = time.time()
                    ts = datetime.now().strftime("%H:%M:%S")
                    print_success(f"[{ts}] PIR Gate ACTIVATED - Session started")

                elif not is_on and session_active:
                    # Session ended (ON -> OFF)
                    session_active = False
                    duration = time.time() - start_time
                    ts = datetime.now().strftime("%H:%M:%S")
                    print_success(
                        f"[{ts}] PIR Gate DEACTIVATED - Duration: {duration:.1f}s"
                    )

                time.sleep(poll_interval)

        except KeyboardInterrupt:
            print()
            if session_active:
                duration = time.time() - start_time
                ts = datetime.now().strftime("%H:%M:%S")
                print_info(
                    f"[{ts}] Logger stopped - Session was "
                    f"{duration:.1f}s (still active)"
                )
            else:
                print_info("PIR Session Logger stopped")

    return pir_logger_action


def create_menu_actions(ctrl: RelayController) -> Tuple[MenuAction, ...]:
    """
    Create menu actions for the relay controller.

    Factory function that binds controller to action handlers.
    Delegates to specialized sub-factories to manage complexity.
    """
    set_relay = _create_set_relay_action
    cycle_relay = _create_cycle_relay_action

    all_off, all_on, cycle_all, chase = _create_all_relays_actions(ctrl)
    status, dev_info = _create_status_actions(ctrl)
    fan_led_on, fan_led_off = _create_multi_relay_actions(ctrl)
    blink_led, beep_buzzer, hw_flash = _create_special_actions(ctrl)
    pir_logger = _create_pir_logger_action(ctrl)

    # Build the menu action tuple (immutable)
    return (
        MenuAction(
            "1",
            "Fan ON    (CH1)",
            set_relay(ctrl, "fan", RelayState.ON),
        ),
        MenuAction(
            "2",
            "Fan OFF   (CH1)",
            set_relay(ctrl, "fan", RelayState.OFF),
        ),
        MenuAction(
            "3",
            "Green LED ON    (CH2)",
            set_relay(ctrl, "green_led", RelayState.ON),
        ),
        MenuAction(
            "4",
            "Green LED OFF   (CH2)",
            set_relay(ctrl, "green_led", RelayState.OFF),
        ),
        MenuAction(
            "5",
            "Buzzer ON (CH3)",
            set_relay(ctrl, "buzzer", RelayState.ON),
        ),
        MenuAction(
            "6",
            "Buzzer OFF(CH3)",
            set_relay(ctrl, "buzzer", RelayState.OFF),
        ),
        MenuAction("7", "Cycle Fan", cycle_relay(ctrl, "fan")),
        MenuAction("8", "Cycle Green LED", cycle_relay(ctrl, "green_led")),
        MenuAction("9", "Cycle Buzzer", cycle_relay(ctrl, "buzzer")),
        MenuAction("y", "Cycle Red LED", cycle_relay(ctrl, "red_led")),
        MenuAction("w", "Cycle Alarm", cycle_relay(ctrl, "alarm")),
        MenuAction("a", "Cycle ALL (On/Off)", cycle_all),
        MenuAction("c", "Chase test", chase),
        MenuAction("s", "Show relay status", status),
        MenuAction("f", "Fan+Green LED ON together", fan_led_on),
        MenuAction("g", "Fan+Green LED OFF together", fan_led_off),
        MenuAction("o", "ALL OFF", all_off),
        MenuAction("p", "ALL ON", all_on),
        MenuAction(
            "r",
            "Red LED ON (CH4)",
            set_relay(ctrl, "red_led", RelayState.ON),
        ),
        MenuAction(
            "t",
            "Red LED OFF(CH4)",
            set_relay(ctrl, "red_led", RelayState.OFF),
        ),
        MenuAction(
            "u",
            "Alarm ON (CH5)",
            set_relay(ctrl, "alarm", RelayState.ON),
        ),
        MenuAction(
            "i",
            "Alarm OFF(CH5)",
            set_relay(ctrl, "alarm", RelayState.OFF),
        ),
        MenuAction("b", "Blink Green LED (software)", blink_led),
        MenuAction("h", "Hardware Flash Green LED", hw_flash),
        MenuAction("z", "Beep Buzzer", beep_buzzer),
        MenuAction("v", "Show device info", dev_info),
        # PIR Gate (CH8) - "Double Gate" with PIR sensor
        MenuAction(
            "m",
            "PIR Gate ON  (CH8) - Enable motion-triggered load",
            set_relay(ctrl, "pir_gate", RelayState.ON),
        ),
        MenuAction(
            "n",
            "PIR Gate OFF (CH8) - Lockout PIR sensor",
            set_relay(ctrl, "pir_gate", RelayState.OFF),
        ),
        MenuAction("x", "Cycle PIR Gate", cycle_relay(ctrl, "pir_gate")),
        MenuAction("l", "PIR Session Logger (stdout)", pir_logger),
    )


def print_menu(actions: Tuple[MenuAction, ...]) -> None:
    """Print the command menu."""
    print("\n--- Command Menu ---")
    for action in actions:
        print(f"{action.key}. {action.description}")
    print("0. Exit")


def run_menu_loop(actions: Tuple[MenuAction, ...]) -> None:
    """
    Run the interactive menu loop.

    Side effects: reads stdin, prints to stdout.
    """
    action_map: Dict[str, MenuAction] = {a.key: a for a in actions}

    while True:
        print_menu(actions)
        choice = input("\nSelect: ").strip().lower()

        if choice == "0":
            break

        action = action_map.get(choice)
        if action is None:
            print_error("Invalid choice")
            continue

        action.handler()


# =============================================================================
# Port Selection (Interactive I/O)
# =============================================================================


def select_port_interactive(specified_port: Optional[str]) -> Result[str]:
    """
    Select a serial port, interactively if needed.

    Args:
        specified_port: Port from command line, or None for auto-detect.
    """
    if specified_port:
        return Result.ok(specified_port)

    print_info("Scanning for RS-485 adapters...")
    ports = discover_serial_ports()
    print(format_port_list(ports))

    # Try auto-selection first
    auto_result = auto_select_port(ports)
    if auto_result.is_ok:
        port = auto_result.unwrap()
        print_success(f"Auto-selected: {port}")
        return Result.ok(port)

    # Interactive selection
    candidates = find_rs485_candidates(ports)
    if not candidates:
        return Result.err("No suitable serial ports found")

    print("\nSelect a port:")
    for idx, port in enumerate(candidates, start=1):
        print(f"  {idx}. {port.device}")

    while True:
        choice = input("Enter number: ").strip()
        if choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(candidates):
                return Result.ok(candidates[idx].device)
        print_error("Invalid selection")


# =============================================================================
# Argument Parsing
# =============================================================================


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Waveshare Modbus RTU Relay Tester",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "-p",
        "--port",
        type=str,
        default=None,
        help="Serial port (e.g., COM4, /dev/ttyUSB0)",
    )
    parser.add_argument(
        "-b",
        "--baud",
        type=int,
        default=9600,
        help="Baud rate",
    )
    parser.add_argument(
        "-s",
        "--slave",
        type=int,
        default=1,
        help="Modbus slave ID",
    )
    parser.add_argument(
        "-S",
        "--status",
        action="store_true",
        help="One-shot: show relay status then exit",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Enable debug logging"
    )
    return parser.parse_args()


# =============================================================================
# Main Entry Point
# =============================================================================


def main() -> int:
    """
    Main entry point.

    Returns exit code (0 for success, non-zero for error).
    """
    args = parse_args()
    setup_logging(args.verbose)

    # Select port (still needed for one-shot status)
    port_result = select_port_interactive(args.port)
    if port_result.is_err:
        print_error(port_result.error or "Port selection failed")
        return 1

    port = port_result.unwrap()

    # Create configuration (immutable)
    config = ModbusConfig(
        port=port,
        baudrate=args.baud,
        slave_id=args.slave,
    )

    # Create board configuration (immutable)
    board = create_default_board()

    print_info(f"Connecting to {config.port} at {config.baudrate} baud...")

    try:
        with connect_relay_controller(config, board) as controller:
            print_success(f"Connected to {config.port}")

            if args.status:
                ok = print_status_once(controller)
                # Exit immediately to avoid falling into the interactive menu
                return 0 if ok else 1

            actions = create_menu_actions(controller)
            run_menu_loop(actions)

    except ConnectionError as e:
        print_error(f"Connection failed: {e}")
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.")
        return 130

    print_success("Connection closed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
