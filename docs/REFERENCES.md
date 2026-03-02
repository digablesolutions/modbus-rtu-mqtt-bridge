# Protocol & Hardware References

This page collects external references used by this project for Modbus RTU behavior and Waveshare relay board semantics.

## Waveshare Relay Board

- Waveshare wiki (8CH Modbus RTU Relay):
  - https://www.waveshare.com/wiki/Modbus_RTU_Relay_(B)
- Product page (hardware variants, manuals/downloads):
  - https://www.waveshare.com/modbus-rtu-relay.htm

## Modbus Protocol

- Modbus Application Protocol Specification V1.1b3:
  - https://modbus.org/docs/Modbus_Application_Protocol_V1_1b3.pdf
- Modbus over Serial Line Specification & Implementation Guide V1.02:
  - https://modbus.org/docs/Modbus_over_serial_line_V1_02.pdf

## Python Client Stack

- pymodbus documentation:
  - https://pymodbus.readthedocs.io/
- paho-mqtt Python client docs:
  - https://eclipse.dev/paho/index.php?page=clients/python/index.php

## Notes for This Repository

- Register constants used by this project are defined in `src/modbus_relay_control/modbus_adapter.py` (`WaveshareRegisters`).
- Channel mapping (`fan`, `green_led`, `buzzer`, `red_led`, `alarm`, `pir_gate`) is defined in `src/modbus_relay_control/relay_core.py` (`create_default_board`).
- Always verify board firmware/manual revisions before changing register assumptions.
