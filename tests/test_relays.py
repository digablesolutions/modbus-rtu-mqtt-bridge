import time

import serial.tools.list_ports
from pymodbus.client import ModbusSerialClient

# --- CONFIGURATION ---
# The Slave ID is usually 1 by default for these Modbus boards.
# Common baudrates for these boards are 9600 or 115200.
SLAVE_ID = 1
BAUD_RATE = 9600

# Waveshare Modbus RTU relay boards typically expose relays
# as coils starting at 0.
# CH1 -> coil 0, CH2 -> coil 1, CH3 -> coil 2, CH4 -> coil 3
RELAYS: dict[str, dict[str, object]] = {
    "fan": {"coil": 0, "label": "Fan (CH1)"},
    "green_led": {"coil": 1, "label": "Green LED (CH2)"},
    "buzzer": {"coil": 2, "label": "Buzzer (CH3)"},
    "red_led": {"coil": 3, "label": "Red LED (CH4)"},
    "alarm": {"coil": 4, "label": "Alarm (CH5)"},
}


def _write_coil(client: ModbusSerialClient, address: int, value: bool | int) -> None:
    """Write a single coil with pymodbus argument compatibility.

    value can be bool (True/False) or int for Waveshare extended commands
    like flash-on (address 0x0200+ch,
    value=delay in 100ms units).
    """
    for kw in ("device_id", "unit", None):
        try:
            if kw is None:
                client.write_coil(address, value)
            else:
                client.write_coil(address, value, **{kw: SLAVE_ID})
            return
        except TypeError:
            continue


def _read_coils(
    client: ModbusSerialClient, address: int, count: int
) -> list[bool] | None:
    """Read coils and return list[bool] or None on error."""
    # pymodbus 3.11+ uses keyword-only args after address
    try:
        rr = client.read_coils(address, count=count, device_id=SLAVE_ID)
    except Exception:
        return None

    if rr is None or (hasattr(rr, "isError") and rr.isError()):
        return None

    bits = getattr(rr, "bits", None)
    if bits is None:
        return None

    try:
        bit_list = list(bits)
    except TypeError:
        return None

    return [bool(b) for b in bit_list[:count]]


def _read_register(
    client: ModbusSerialClient, address: int, count: int = 1
) -> list[int] | None:
    """Read holding registers and return list[int] or None on error."""
    # pymodbus 3.11+ uses keyword-only args after address
    try:
        rr = client.read_holding_registers(
            address,
            count=count,
            device_id=SLAVE_ID,
        )
    except Exception:
        return None

    if rr is None or (hasattr(rr, "isError") and rr.isError()):
        return None

    regs = getattr(rr, "registers", None)
    if regs is None:
        return None

    return list(regs[:count])


def find_usb_rs485_adapter():
    """Locates the COM port for the USB-to-RS485 adapter."""
    ports = list(serial.tools.list_ports.comports())
    print("Scanning for USB-to-RS485 adapters...")
    candidates: list[str] = []
    for p in ports:
        print(f"Found: {p.device} - {p.description}")
        desc = (p.description or "").lower()
        if any(term in desc for term in ("usb", "serial", "uart", "ch340")):
            candidates.append(p.device)

    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    print("\nMultiple candidate serial ports found:")
    for idx, dev in enumerate(candidates, start=1):
        print(f"{idx}. {dev}")
    while True:
        choice = input("Select port number: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(candidates):
            return candidates[int(choice) - 1]
        print("Invalid selection.")


def _set_relay(client: ModbusSerialClient, relay_key: str, state: bool) -> None:
    relay = RELAYS[relay_key]
    coil = int(relay["coil"])
    _write_coil(client, coil, state)


def _set_multiple_relays(
    client: ModbusSerialClient, relay_keys: list[str], state: bool
) -> None:
    """Set multiple relays to the same state using function 0x0F."""
    # Build a bitmask for relays 0-7; set bits for the ones we want
    bitmask = 0
    for key in relay_keys:
        coil = int(RELAYS[key]["coil"])
        if state:
            bitmask |= 1 << coil
        # else leave bit 0 (off)
    # Use write_coils (function 0x0F) to write 8 coils starting at 0
    values = [(bitmask >> i) & 1 == 1 for i in range(8)]
    for kw in ("device_id", "unit", None):
        try:
            if kw is None:
                client.write_coils(0, values)
            else:
                client.write_coils(0, values, **{kw: SLAVE_ID})
            return
        except TypeError:
            continue


def _all_relays_off(client: ModbusSerialClient) -> None:
    """Turn all relays OFF using Waveshare address 0x00FF."""
    # Per spec: 01 05 00 FF 00 00 => all relays off
    _write_coil(client, 0x00FF, False)


def _all_relays_on(client: ModbusSerialClient) -> None:
    """Turn all relays ON using Waveshare address 0x00FF."""
    # Per spec: 01 05 00 FF FF 00 => all relays on
    _write_coil(client, 0x00FF, True)


def _write_register(client: ModbusSerialClient, address: int, value: int) -> bool:
    """Write a single holding register (function 0x06).

    Returns True on success.
    """
    try:
        rr = client.write_register(address, value, device_id=SLAVE_ID)
    except Exception:
        return False

    return not (rr is None or (hasattr(rr, "isError") and rr.isError()))


def _hardware_flash(
    client: ModbusSerialClient, relay_key: str, delay_100ms: int
) -> bool:
    """Use Waveshare hardware flash command (function 0x06).

    Per Waveshare V3 spec:
      - Flash ON: address = 0x0200 + channel (1-based),
        value = delay in 100ms units

    NOTE: V2.00 firmware does NOT support hardware flash commands.
    """
    coil = int(RELAYS[relay_key]["coil"])
    channel = coil + 1  # Waveshare channels are 1-based

    # Try known flash register addresses
    for addr in [0x0200 + channel, 0x0300 + channel, 0x0200 + coil]:
        if _write_register(client, addr, delay_100ms):
            return True

    return False


def _blink_relay(
    client: ModbusSerialClient, relay_key: str, on_ms: int, count: int = 1
) -> None:
    """Blink a relay ON then OFF (software-based, works on all firmware).

    on_ms: How long to stay ON in milliseconds.
    count: Number of blinks.
    """
    for i in range(count):
        _set_relay(client, relay_key, True)
        time.sleep(on_ms / 1000.0)
        _set_relay(client, relay_key, False)
        if i < count - 1:
            time.sleep(on_ms / 1000.0)  # gap between blinks


def _set_relay_and_print(
    client: ModbusSerialClient, relay_key: str, state: bool
) -> None:
    _set_relay(client, relay_key, state)
    label = str(RELAYS[relay_key]["label"])
    print(f"[✓] {label} should be {'ON' if state else 'OFF'}")


def _cycle_relay(
    client: ModbusSerialClient, relay_key: str, interval_s: float = 2.0
) -> None:
    label = str(RELAYS[relay_key]["label"])
    print(f"[!] Cycling {label}... Press Ctrl+C to stop.")
    try:
        while True:
            print("ON...")
            _set_relay(client, relay_key, True)
            time.sleep(interval_s)
            print("OFF...")
            _set_relay(client, relay_key, False)
            time.sleep(interval_s)
    except KeyboardInterrupt:
        print("\nCycle stopped.")


def _cycle_all(client: ModbusSerialClient, interval_s: float = 2.0) -> None:
    print("[!] Cycling ALL relays... Press Ctrl+C to stop.")
    try:
        while True:
            print("ALL ON...")
            for key in RELAYS:
                _set_relay(client, key, True)
            time.sleep(interval_s)
            print("ALL OFF...")
            for key in RELAYS:
                _set_relay(client, key, False)
            time.sleep(interval_s)
    except KeyboardInterrupt:
        print("\nCycle stopped.")


def _chase_test(client: ModbusSerialClient, interval_s: float = 0.5) -> None:
    order = list(RELAYS.keys())
    print("[!] Chase test. Press Ctrl+C to stop.")
    try:
        while True:
            for key in order:
                for off_key in order:
                    _set_relay(client, off_key, False)
                _set_relay(client, key, True)
                time.sleep(interval_s)
    except KeyboardInterrupt:
        print("\nChase stopped.")


def _show_status(client: ModbusSerialClient) -> None:
    relay_count = len(RELAYS)
    states = _read_coils(client, 0, relay_count)
    # Waveshare examples commonly read 8 channels at once; fall back to that.
    if states is None:
        states = _read_coils(client, 0, 8)
        if states is not None:
            states = states[:relay_count]
    if states is None:
        print("[!] Failed to read coil status.")
        return

    labels = [str(RELAYS[key]["label"]) for key in RELAYS]
    for label, state in zip(labels, states, strict=False):
        print(f"- {label}: {'ON' if state else 'OFF'}")


def _fan_and_led_on(client: ModbusSerialClient) -> None:
    """Turn Fan (CH1) and Green LED (CH2) ON together, Buzzer OFF."""
    _set_multiple_relays(client, ["fan", "green_led"], True)
    print("[✓] Fan + Green LED should be ON (Buzzer OFF)")


def _fan_and_led_off(client: ModbusSerialClient) -> None:
    """Turn Fan (CH1) and Green LED (CH2) OFF together."""
    _set_multiple_relays(client, ["fan", "green_led"], False)
    print("[✓] Fan + Green LED should be OFF")


def _do_all_off(client: ModbusSerialClient) -> None:
    _all_relays_off(client)
    print("[✓] All relays should be OFF")


def _flash_led_blink(client: ModbusSerialClient) -> None:
    """Blink Green LED ON for 500ms then OFF."""
    print("[...] Blinking Green LED (software)...")
    _blink_relay(client, "green_led", on_ms=500, count=1)
    print("[✓] Green LED blink done")


def _flash_buzzer_beep(client: ModbusSerialClient) -> None:
    """Beep Buzzer for 300ms."""
    print("[...] Beeping buzzer (software)...")
    _blink_relay(client, "buzzer", on_ms=300, count=1)
    print("[✓] Buzzer beep done")


def _hardware_flash_led(client: ModbusSerialClient) -> None:
    """Try hardware flash command for Green LED (CH2)."""
    print("[...] Trying HARDWARE flash for Green LED (5 x 100ms = 500ms)...")
    if _hardware_flash(client, "green_led", 5):
        print("[✓] Hardware flash command sent!")
    else:
        print("[!] Hardware flash failed - your board may not support it")
        print("    Falling back to software blink...")
        _blink_relay(client, "green_led", on_ms=500, count=1)
        print("[✓] Software blink done")


def _show_device_info(client: ModbusSerialClient) -> None:
    """Read and display device info (software version, address).

    Per Waveshare V3 spec:
      - Software version register: 0x8000 (function 0x03)
        Value e.g. 0x012C = 300 = V3.00
      - Device address register: 0x4000 (function 0x03)
    """
    print("[...] Reading device info...")

    # Read software version from register 0x8000
    version_regs = _read_register(client, 0x8000, 1)
    if version_regs:
        raw_version = version_regs[0]
        major = raw_version // 100
        minor = raw_version % 100
        print(f"- Software Version: V{major}.{minor:02d} (raw: 0x{raw_version:04X})")
    else:
        print("- Software Version: [!] Read failed (may not be supported)")

    # Read device address from register 0x4000
    addr_regs = _read_register(client, 0x4000, 1)
    if addr_regs:
        print(f"- Device Address: {addr_regs[0]} (0x{addr_regs[0]:02X})")
    else:
        print("- Device Address: [!] Read failed")

    # Always show configured values
    print(f"- Configured Slave ID: {SLAVE_ID}")
    print(f"- Baud Rate: {BAUD_RATE}")


def test_relays():
    port = find_usb_rs485_adapter()

    if not port:
        print(
            "\n[!] Error: No USB Serial adapter found. Check your physical connection."
        )
        return

    print(f"\n[+] Connecting to {port} at {BAUD_RATE} baud...")

    # Initialize Modbus Client for Windows
    client = ModbusSerialClient(
        port=port,
        baudrate=BAUD_RATE,
        parity="N",
        stopbits=1,
        bytesize=8,
        timeout=1,
    )

    if not client.connect():
        print("[!] Failed to connect to the COM port.")
        return

    try:
        menu_actions: dict[str, tuple[str, callable[[], None]]] = {
            "1": (
                "Fan ON    (CH1)",
                lambda: _set_relay_and_print(client, "fan", True),
            ),
            "2": (
                "Fan OFF   (CH1)",
                lambda: _set_relay_and_print(client, "fan", False),
            ),
            "3": (
                "Green LED ON    (CH2)",
                lambda: _set_relay_and_print(client, "green_led", True),
            ),
            "4": (
                "Green LED OFF   (CH2)",
                lambda: _set_relay_and_print(client, "green_led", False),
            ),
            "5": (
                "Buzzer ON (CH3)",
                lambda: _set_relay_and_print(client, "buzzer", True),
            ),
            "6": (
                "Buzzer OFF(CH3)",
                lambda: _set_relay_and_print(client, "buzzer", False),
            ),
            "r": (
                "Red LED ON (CH4)",
                lambda: _set_relay_and_print(client, "red_led", True),
            ),
            "t": (
                "Red LED OFF(CH4)",
                lambda: _set_relay_and_print(client, "red_led", False),
            ),
            "u": (
                "Alarm ON (CH5)",
                lambda: _set_relay_and_print(client, "alarm", True),
            ),
            "i": (
                "Alarm OFF(CH5)",
                lambda: _set_relay_and_print(client, "alarm", False),
            ),
            "7": ("Cycle Fan", lambda: _cycle_relay(client, "fan")),
            "8": ("Cycle Green LED", lambda: _cycle_relay(client, "green_led")),
            "9": (
                "Cycle Buzzer",
                lambda: _cycle_relay(client, "buzzer"),
            ),
            "y": ("Cycle Red LED", lambda: _cycle_relay(client, "red_led")),
            "w": ("Cycle Alarm", lambda: _cycle_relay(client, "alarm")),
            "a": ("Cycle ALL (On/Off)", lambda: _cycle_all(client)),
            "c": (
                "Chase test (Fan->Green LED->Buzzer->Red LED)",
                lambda: _chase_test(client),
            ),
            "s": ("Show coil status", lambda: _show_status(client)),
            "f": ("Fan+Green LED ON together", lambda: _fan_and_led_on(client)),
            "g": (
                "Fan+Green LED OFF together",
                lambda: _fan_and_led_off(client),
            ),
            "o": (
                "ALL OFF (all relays)",
                lambda: _do_all_off(client),
            ),
            "b": ("Blink Green LED (software)", lambda: _flash_led_blink(client)),
            "h": (
                "Hardware Flash Green LED",
                lambda: _hardware_flash_led(client),
            ),
            "z": (
                "Beep Buzzer (software)",
                lambda: _flash_buzzer_beep(client),
            ),
            "v": (
                "Show device info (version)",
                lambda: _show_device_info(client),
            ),
        }

        while True:
            print("\n--- Command Menu ---")
            for key, (desc, _) in menu_actions.items():
                print(f"{key}. {desc}")
            print("0. Exit")

            choice = input("\nSelect an option: ").strip().lower()
            if choice == "0":
                break

            action = menu_actions.get(choice)
            if action is None:
                print("Invalid choice.")
                continue

            _, handler = action
            handler()

    except Exception as e:
        print(f"An error occurred: {e}")
    finally:
        client.close()
        print("Connection closed.")


if __name__ == "__main__":
    # Ensure pymodbus is installed: pip install pymodbus pyserial
    test_relays()
