# Jetson Deployment Runbook

This runbook is aligned with the current repository layout and scripts, and is intended for Jetson-based deployments (for example `/dev/ttyTHS1` serial on Jetson carrier boards).

## Scope

- Target runtime: Linux on NVIDIA Jetson (systemd-managed service)
- Modbus transport: RS-485 serial (`/dev/tty*`)
- MQTT transport: broker reachable over LAN/WAN

## Prerequisites

- Python 3.8+ available on target
- `uv` installed on target host
- Service account has access to serial device (for example member of `dialout`)
- MQTT broker reachable from Jetson (`1883` or TLS `8883`)
- Repo copied to target host under `/opt/modbusrtu2mqtt`

## Files Used for Deployment

- Service template: `config/systemd/modbusrtu2mqtt.service`
- Environment defaults: `config/modbusrtu2mqtt.default`
- Recovery helper: `scripts/recover_bridge.sh`

## 1) Prepare Target Host

```bash
sudo mkdir -p /opt/modbusrtu2mqtt
sudo rsync -a --delete /path/to/repo/ /opt/modbusrtu2mqtt/
cd /opt/modbusrtu2mqtt
uv sync
```

## 2) Install Service + Defaults

```bash
sudo cp config/systemd/modbusrtu2mqtt.service /etc/systemd/system/modbusrtu2mqtt.service
sudo cp config/modbusrtu2mqtt.default /etc/default/modbusrtu2mqtt
sudo chmod +x scripts/recover_bridge.sh
sudo systemctl daemon-reload
sudo systemctl enable modbusrtu2mqtt
```

## 3) Configure Environment

Edit `/etc/default/modbusrtu2mqtt` and set at minimum:

```bash
MODBUS_PORT=/dev/ttyTHS1
MODBUS_BAUD=9600
MODBUS_SLAVE=1
MQTT_HOST=localhost
MQTT_PORT=1883
MQTT_BASE_TOPIC=modbus/relay
```

Optional TLS/auth fields are documented in the same defaults file.

## 4) Start and Verify

```bash
sudo systemctl start modbusrtu2mqtt
sudo systemctl status modbusrtu2mqtt --no-pager
sudo journalctl -u modbusrtu2mqtt -n 100 -o short-iso

# Optional: start on boot immediately
sudo systemctl enable --now modbusrtu2mqtt
```

## 5) MQTT Verification

```bash
# online/offline retained status
mosquitto_sub -h <broker> -t "modbus/relay/bridge/status" -v

# periodic heartbeat
mosquitto_sub -h <broker> -t "modbus/relay/bridge/heartbeat" -v

# command/result events
mosquitto_sub -h <broker> -t "modbus/relay/bridge/events" -v

# retained relay states
mosquitto_sub -h <broker> -t "modbus/relay/+" -v
```

## 6) Recovery Operations

```bash
sudo /opt/modbusrtu2mqtt/scripts/recover_bridge.sh status
sudo /opt/modbusrtu2mqtt/scripts/recover_bridge.sh check-health
sudo /opt/modbusrtu2mqtt/scripts/recover_bridge.sh restart
sudo /opt/modbusrtu2mqtt/scripts/recover_bridge.sh backup
sudo /opt/modbusrtu2mqtt/scripts/recover_bridge.sh rollback
```

## Notes

- Health checks in the bridge run every 60 seconds and warn when Modbus/MQTT has been silent for over 5 minutes.
- systemd hardening options (watchdog, restart limits, memory/cpu caps) are defined in `config/systemd/modbusrtu2mqtt.service`.
- For Windows integration validation, use `tests/integration/mqtt_smoketest.ps1`.

## Validated in This Repo

- End-to-end smoke test on Windows host controlling COM4: `tests/integration/mqtt_smoketest.ps1`
- Bridge runtime assumptions for Jetson: `/dev/ttyTHS1` default serial path and systemd deployment via `config/systemd/modbusrtu2mqtt.service`
