#!/usr/bin/env python3
"""Quick test script for relay CLI operations."""

import subprocess
import sys


def run_cli_command(port: str, menu_choice: str, wait_seconds: float = 1.0) -> str:
    """Run a single CLI command and return output."""
    try:
        # Use echo to pipe input to CLI
        import platform

        if platform.system() == "Windows":
            # Windows command: echo selections | python relay_cli.py
            cmd = f"echo {menu_choice}^n0 | python relay_cli.py -p {port}"
            result = subprocess.run(
                cmd,
                shell=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=15,
            )
            return result.stdout + result.stderr
        else:
            # Unix/Linux
            input_str = f"{menu_choice}\n0\n"
            result = subprocess.run(
                [sys.executable, "relay_cli.py", "-p", port],
                input=input_str,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=15,
            )
            return result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        return "[TIMEOUT] Command took too long"
    except Exception as e:
        return f"[ERROR] {e}"


if __name__ == "__main__":
    port = "COM4"

    print("Testing relay CLI...")
    print("=" * 60)

    # Test device info
    print("\n[TEST] Show device info (v):")
    output = run_cli_command(port, "v", wait_seconds=0.5)
    if "Firmware:" in output or "Device Address:" in output:
        print("✓ Device info readable")
    else:
        print("✗ No device info in output")

    # Test relay status
    print("\n[TEST] Show relay status (s):")
    output = run_cli_command(port, "s", wait_seconds=0.5)
    if "ON" in output or "OFF" in output:
        print("✓ Relay status readable")
    else:
        print("✗ No relay status in output")

    # Test turn on
    print("\n[TEST] Turn on Fan (1):")
    output = run_cli_command(port, "1", wait_seconds=0.5)
    if "[✓]" in output:
        print("✓ Fan ON command successful")
    else:
        print("✗ Command may have failed")

    # Test turn off
    print("\n[TEST] Turn off Fan (2):")
    output = run_cli_command(port, "2", wait_seconds=0.5)
    if "[✓]" in output:
        print("✓ Fan OFF command successful")
    else:
        print("✗ Command may have failed")

    print("\n" + "=" * 60)
    print("✅ CLI test completed")
