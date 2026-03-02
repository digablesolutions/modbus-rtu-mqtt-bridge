"""MQTT bridge for Modbus relay control."""

from __future__ import annotations

import argparse
import json
import logging
import platform
import signal
import sys
import time
import uuid
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

try:
    import paho.mqtt.client as mqtt

    MQTT_AVAILABLE = True
except ImportError:
    MQTT_AVAILABLE = False
    print("ERROR: paho-mqtt not installed. Install with: pip install paho-mqtt")
    sys.exit(1)

from .modbus_adapter import RelayController, connect_relay_controller
from .relay_core import (
    ModbusConfig,
    RelayState,
    create_default_board,
)

logger = logging.getLogger(__name__)

# MQTT Configuration
MQTT_CLIENT_ID = "modbusrtu2mqtt"
MQTT_DEFAULT_HOST = "localhost"
MQTT_DEFAULT_PORT = 1883
MQTT_DEFAULT_BASE_TOPIC = "modbus/relay"

MQTT_DEFAULT_KEEPALIVE = 60
MQTT_DEFAULT_STATUS_TOPIC_SUFFIX = "bridge/status"
MQTT_DEFAULT_HEARTBEAT_TOPIC_SUFFIX = "bridge/heartbeat"
MQTT_DEFAULT_EVENTS_TOPIC_SUFFIX = "bridge/events"
MAX_PENDING_PUBLISH = 128


@dataclass(frozen=True)
class MQTTConfig:
    host: str
    port: int = MQTT_DEFAULT_PORT
    base_topic: str = MQTT_DEFAULT_BASE_TOPIC
    client_id: str = MQTT_CLIENT_ID
    keepalive: int = MQTT_DEFAULT_KEEPALIVE
    username: Optional[str] = None
    password: Optional[str] = None
    status_topic: Optional[str] = None
    events_topic: Optional[str] = None
    heartbeat_seconds: float = 30.0
    tls: bool = False
    tls_ca: Optional[str] = None
    tls_cert: Optional[str] = None
    tls_key: Optional[str] = None
    tls_insecure: bool = False


class MQTTRelayBridge:
    """Bridges Modbus relay controller to MQTT."""

    def __init__(
        self,
        modbus_config: ModbusConfig,
        mqtt_config: MQTTConfig,
    ) -> None:
        self.modbus_config = modbus_config
        self.mqtt_host = mqtt_config.host
        self.mqtt_port = mqtt_config.port
        self.mqtt_base_topic = mqtt_config.base_topic
        self.mqtt_client_id = mqtt_config.client_id
        self.mqtt_keepalive = mqtt_config.keepalive
        self.mqtt_heartbeat_seconds = float(mqtt_config.heartbeat_seconds)
        self._start_time = time.time()

        if mqtt_config.status_topic:
            self.mqtt_status_topic = mqtt_config.status_topic
        else:
            self.mqtt_status_topic = (
                f"{self.mqtt_base_topic}/{MQTT_DEFAULT_STATUS_TOPIC_SUFFIX}"
            )

        if mqtt_config.events_topic:
            self.mqtt_events_topic = mqtt_config.events_topic
        else:
            self.mqtt_events_topic = (
                f"{self.mqtt_base_topic}/{MQTT_DEFAULT_EVENTS_TOPIC_SUFFIX}"
            )

        self.mqtt_heartbeat_topic = (
            f"{self.mqtt_base_topic}/{MQTT_DEFAULT_HEARTBEAT_TOPIC_SUFFIX}"
        )

        self.controller: Optional[RelayController] = None
        self.connected = False
        self._pending_publish: Dict[str, str] = {}

        # MQTT client setup
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=self.mqtt_client_id
        )
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.on_disconnect = self._on_disconnect

        # Automatic reconnect backoff (paho handles the reconnection loop).
        self.client.reconnect_delay_set(min_delay=1, max_delay=60)

        # LWT (Last Will): broker publishes retained status if we disappear.
        self.client.will_set(
            self.mqtt_status_topic,
            payload=self._status_payload("offline"),
            qos=1,
            retain=True,
        )

        if mqtt_config.username:
            self.client.username_pw_set(
                mqtt_config.username,
                mqtt_config.password or "",
            )

        if mqtt_config.tls:
            # TLS can be enabled with broker-side certificates and (optionally)
            # client certificates.
            self.client.tls_set(
                ca_certs=mqtt_config.tls_ca,
                certfile=mqtt_config.tls_cert,
                keyfile=mqtt_config.tls_key,
            )
            if mqtt_config.tls_insecure:
                self.client.tls_insecure_set(True)

        self.running = False

        # Health tracking: detect stalled connections
        self._last_modbus_ok = time.time()
        self._last_mqtt_ok = time.time()
        self._health_check_interval = 60  # seconds
        self._health_alert_threshold = 300  # 5 minutes of silence = alert

    def _status_payload(self, status: str) -> str:
        return json.dumps(
            {
                "status": status,
                "ts": int(time.time()),
                "client_id": self.mqtt_client_id,
                "node": platform.node(),
                "uptime_s": int(time.time() - self._start_time),
            }
        )

    def _heartbeat_payload(self) -> str:
        return json.dumps(
            {
                "ts": int(time.time()),
                "client_id": self.mqtt_client_id,
                "node": platform.node(),
                "uptime_s": int(time.time() - self._start_time),
                "modbus_port": self.modbus_config.port,
                "modbus_slave": self.modbus_config.slave_id,
                "mqtt_connected": self.connected,
            }
        )

    def _publish_event(self, payload_obj: dict) -> None:
        if not self.connected:
            # Events are non-retained.
            # If we're offline there's nothing to deliver.
            return
        try:
            payload = json.dumps(payload_obj)
            self.client.publish(
                self.mqtt_events_topic,
                payload=payload,
                qos=1,
                retain=False,
            )
        except Exception:
            logger.exception("Failed to publish event")

    def _flush_pending_publish(self) -> None:
        if not self.connected:
            return
        if not self._pending_publish:
            return

        topics = list(self._pending_publish.keys())
        for topic in topics:
            payload = self._pending_publish.get(topic)
            if payload is None:
                continue
            try:
                result = self.client.publish(
                    topic,
                    payload,
                    qos=1,
                    retain=True,
                )
                if result.rc == mqtt.MQTT_ERR_SUCCESS:
                    self._pending_publish.pop(topic, None)
            except Exception:
                # Keep it queued; we'll retry after next reconnect/loop.
                return

    def _queue_retained(self, topic: str, payload: str) -> None:
        if len(self._pending_publish) >= MAX_PENDING_PUBLISH:
            return
        self._pending_publish[topic] = payload

    def _publish_retained(self, topic: str, payload: str) -> bool:
        if not self.connected:
            self._queue_retained(topic, payload)
            return False
        try:
            result = self.client.publish(topic, payload, qos=1, retain=True)
            ok = result.rc == mqtt.MQTT_ERR_SUCCESS
            if not ok:
                self._queue_retained(topic, payload)
            return ok
        except Exception:
            logger.exception("Failed to publish retained to %s", topic)
            self._queue_retained(topic, payload)
            return False

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata,
        connect_flags,
        reason_code,
        properties,
    ) -> None:
        """MQTT connection callback."""
        if reason_code == 0:
            self.connected = True
            self._last_mqtt_ok = time.time()  # Track successful connection
            logger.info(
                "Connected to MQTT broker at %s:%d",
                self.mqtt_host,
                self.mqtt_port,
            )

            # Birth message (retained): we are online.
            try:
                self.client.publish(
                    self.mqtt_status_topic,
                    payload=self._status_payload("online"),
                    qos=1,
                    retain=True,
                )
            except Exception:
                logger.exception("Failed to publish online status")

            # Subscribe to command topics
            board = create_default_board()
            for channel_id in board.get_channel_ids():
                topic = f"{self.mqtt_base_topic}/{channel_id}/set"
                self.client.subscribe(topic, qos=1)
                logger.info("Subscribed to %s (QoS 1)", topic)

            # Flush any queued retained state publishes.
            self._flush_pending_publish()
        else:
            self.connected = False
            logger.error("MQTT connection failed with code: %s", reason_code)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata,
        disconnect_flags,
        reason_code,
        properties,
    ) -> None:
        """MQTT disconnect callback."""
        self.connected = False
        if reason_code != 0:
            logger.warning(
                "Disconnected from MQTT unexpectedly (code: %s)", reason_code
            )
        else:
            logger.info("Disconnected from MQTT")

    def _parse_command(
        self,
        payload: str,
    ) -> Optional[Tuple[str, dict, str, str]]:
        """Parse MQTT payload.

        Returns (command, kwargs, request_id, kind).
        """
        # Allow for leading whitespace or UTF-8 BOM.
        normalized = payload.strip().lstrip("\ufeff")

        if normalized.lower() in ("on", "true", "1"):
            return ("turn_on", {}, uuid.uuid4().hex, "simple")
        elif normalized.lower() in ("off", "false", "0"):
            return ("turn_off", {}, uuid.uuid4().hex, "simple")
        elif normalized.lower() == "toggle":
            return ("toggle", {}, uuid.uuid4().hex, "simple")
        elif normalized.startswith("{"):
            try:
                cmd = json.loads(normalized)
                request_id = str(
                    cmd.get("request_id") or cmd.get("id") or uuid.uuid4().hex
                )
                action = cmd.get("action", "").lower()
                if action == "blink":
                    return (
                        "blink",
                        {
                            "ms": int(cmd.get("ms", 500)),
                            "count": int(cmd.get("count", 1)),
                        },
                        request_id,
                        "json",
                    )
                logger.warning("Unknown action: %s", action)
            except ValueError as e:
                logger.error("Failed to parse JSON command: %s", e)
        else:
            logger.warning("Unknown command: %s", normalized)
        return None

    def _perform_command(
        self,
        channel_id: str,
        command: str,
        kwargs: dict,
    ) -> Tuple[bool, Optional[str]]:
        if self.controller is None:
            return (False, "no_controller")

        if command == "toggle":
            status = self.controller.read_status()
            if status.is_err:
                return (False, "status_read_failed")
            current = status.unwrap().get_state(channel_id)
            new_state = RelayState.OFF if current == RelayState.ON else RelayState.ON
            result = self.controller.set_relay(channel_id, new_state)
            return (result.is_ok, None if result.is_ok else str(result.error))

        handlers = {
            "turn_on": lambda: self.controller.turn_on(channel_id),
            "turn_off": lambda: self.controller.turn_off(channel_id),
            "blink": lambda: self.controller.blink(
                channel_id,
                kwargs["ms"],
                kwargs["count"],
            ),
        }
        handler = handlers.get(command)
        if handler is None:
            return (False, "unknown_command")

        result = handler()
        return (result.is_ok, None if result.is_ok else str(result.error))

    def _execute_command(
        self,
        channel_id: str,
        command: str,
        kwargs: dict,
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """Execute a relay command.

        Returns: (ok, error_message, resulting_state)
        where resulting_state is "on"/"off" when available.
        """
        try:
            ok, error = self._perform_command(channel_id, command, kwargs)
            if not ok:
                return (False, error, None)

            # Publish retained state best-effort.
            self.publish_state(channel_id)
            self._last_modbus_ok = time.time()  # Track successful command

            # Attempt to read back the final state for ack payload.
            final_state: Optional[str] = None
            if self.controller is not None:
                status2 = self.controller.read_status()
                if status2.is_ok:
                    st = status2.unwrap().get_state(channel_id)
                    final_state = "on" if st == RelayState.ON else "off"
            return (True, None, final_state)
        except Exception as e:
            logger.exception("Error executing command: %s", e)
            return (False, repr(e), None)

    def _on_message(self, client: mqtt.Client, userdata, message) -> None:
        """MQTT message callback."""
        try:
            parts = message.topic.split("/")
            if len(parts) < 4 or parts[-1] != "set":
                return

            channel_id = parts[-2]
            raw_payload = message.payload.decode("utf-8", errors="replace")

            received_ts = int(time.time())
            start = time.time()

            # Parse command + generate/forward request_id
            cmd_info = self._parse_command(raw_payload)
            if not cmd_info:
                self._publish_event(
                    {
                        "type": "command_result",
                        "ts": received_ts,
                        "client_id": self.mqtt_client_id,
                        "node": platform.node(),
                        "channel": channel_id,
                        "topic": message.topic,
                        "payload": raw_payload[:512],
                        "result": "error",
                        "error": "invalid_payload",
                    }
                )
                return

            command, kwargs, request_id, kind = cmd_info
            ok, error, final_state = self._execute_command(
                channel_id,
                command,
                kwargs,
            )

            duration_ms = int((time.time() - start) * 1000)
            event = {
                "type": "command_result",
                "ts": received_ts,
                "client_id": self.mqtt_client_id,
                "node": platform.node(),
                "channel": channel_id,
                "topic": message.topic,
                "request_id": request_id,
                "command": command,
                "kind": kind,
                "duration_ms": duration_ms,
                "result": "ok" if ok else "error",
            }
            if kwargs:
                event["args"] = kwargs
            if error:
                event["error"] = error
            if final_state is not None:
                event["state"] = final_state

            self._publish_event(event)
        except Exception as e:
            logger.exception("Error handling MQTT message: %s", e)

    def publish_state(self, channel_id: str) -> bool:
        """Publish current relay state to MQTT. Returns True on success."""
        if self.controller is None:
            return False

        status = self.controller.read_status()
        if status.is_err:
            return False

        state = status.unwrap().get_state(channel_id)
        payload = "on" if state == RelayState.ON else "off"
        topic = f"{self.mqtt_base_topic}/{channel_id}"

        return self._publish_retained(topic, payload)

    def publish_all_states(self) -> bool:
        """Publish all relay states to MQTT. Returns True if all succeed."""
        if self.controller is None:
            return False

        status = self.controller.read_status()
        if status.is_err:
            return False

        success = True
        for channel_id, state in status.unwrap().states:
            payload = "on" if state == RelayState.ON else "off"
            topic = f"{self.mqtt_base_topic}/{channel_id}"
            if not self._publish_retained(topic, payload):
                success = False
        return success

    def _check_health(self) -> None:
        """Periodically check if connections are healthy.

        Logs warnings if Modbus or MQTT has been silent for too long.
        This helps detect stalled connections or unresponsive hardware.
        """
        now = time.time()
        modbus_silent = now - self._last_modbus_ok
        mqtt_silent = now - self._last_mqtt_ok

        if modbus_silent > self._health_alert_threshold:
            logger.warning(
                "Modbus has been silent for %.0f seconds (threshold: %.0f)",
                modbus_silent,
                self._health_alert_threshold,
            )
        if mqtt_silent > self._health_alert_threshold:
            logger.warning(
                "MQTT has been silent for %.0f seconds (threshold: %.0f)",
                mqtt_silent,
                self._health_alert_threshold,
            )

        # Publish health event if either connection is stalled
        if (
            modbus_silent > self._health_alert_threshold
            or mqtt_silent > self._health_alert_threshold
        ):
            self._publish_health_alert(modbus_silent, mqtt_silent)

    def _publish_health_alert(self, modbus_silent: float, mqtt_silent: float) -> None:
        """Publish a health alert event to MQTT."""
        now = time.time()
        health_event = {
            "type": "health_alert",
            "ts": int(now),
            "client_id": self.mqtt_client_id,
            "modbus_silent_s": int(modbus_silent),
            "mqtt_silent_s": int(mqtt_silent),
        }
        try:
            self.client.publish(
                f"{self.mqtt_base_topic}/bridge/health",
                payload=json.dumps(health_event),
                qos=0,
                retain=False,
            )
        except Exception:
            logger.exception("Failed to publish health alert")

    def run(self) -> None:
        """Run the MQTT bridge (blocking)."""
        logger.info("=" * 60)
        logger.info("Starting Modbus RTU to MQTT Bridge")
        logger.info("=" * 60)
        logger.info(
            "Modbus: %s @ %d baud, Slave ID: %d",
            self.modbus_config.port,
            self.modbus_config.baudrate,
            self.modbus_config.slave_id,
        )
        logger.info(
            "MQTT: %s:%d, Base Topic: %s",
            self.mqtt_host,
            self.mqtt_port,
            self.mqtt_base_topic,
        )
        logger.info("=" * 60)

        try:
            with connect_relay_controller(
                self.modbus_config, create_default_board()
            ) as controller:
                self.controller = controller
                logger.info("Connected to Modbus relay controller")

                # Connect to MQTT
                logger.info("Connecting to MQTT broker...")
                self.client.connect_async(
                    self.mqtt_host,
                    self.mqtt_port,
                    keepalive=self.mqtt_keepalive,
                )
                self.client.loop_start()

                self.running = True

                # Wait briefly for MQTT connection
                for _ in range(10):
                    if self.connected:
                        logger.info("MQTT connection established")
                        break
                    time.sleep(0.5)
                else:
                    logger.warning("MQTT connection timeout (continuing anyway)")

                # Publish initial states
                time.sleep(0.5)
                if self.publish_all_states():
                    logger.info("Published initial relay states")

                logger.info("Ready to accept MQTT commands\n")

                # Keep running
                last_heartbeat = 0.0
                last_health_check = 0.0
                while self.running:
                    now = time.time()
                    if (
                        self.connected
                        and self.mqtt_heartbeat_seconds > 0
                        and (now - last_heartbeat) >= self.mqtt_heartbeat_seconds
                    ):
                        try:
                            self.client.publish(
                                self.mqtt_heartbeat_topic,
                                payload=self._heartbeat_payload(),
                                qos=0,
                                retain=False,
                            )
                        except Exception:
                            logger.exception("Failed to publish heartbeat")
                        last_heartbeat = now

                    # Health check: detect stalled connections
                    if (now - last_health_check) >= self._health_check_interval:
                        self._check_health()
                        last_health_check = now

                    # Opportunistically flush pending retained states.
                    self._flush_pending_publish()
                    time.sleep(1)

        except KeyboardInterrupt:
            logger.info("Interrupted by user")
        except ConnectionError as e:
            logger.error("Modbus connection error: %s", e)
            sys.exit(1)
        except Exception as e:
            logger.exception("Unexpected error: %s", e)
            sys.exit(1)
        finally:
            logger.info("Shutting down...")
            self.client.loop_stop()
            self.client.disconnect()
            logger.info("Bridge stopped")


def main() -> int:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Modbus RTU to MQTT Bridge",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "-p",
        "--port",
        type=str,
        required=True,
        help="Modbus serial port (e.g., COM4, /dev/ttyTHS1)",
    )
    parser.add_argument(
        "-b",
        "--baud",
        type=int,
        default=9600,
        help="Modbus baud rate",
    )
    parser.add_argument(
        "-s",
        "--slave",
        type=int,
        default=1,
        help="Modbus slave ID",
    )
    parser.add_argument(
        "--mqtt-host",
        type=str,
        required=True,
        help="MQTT broker host",
    )
    parser.add_argument(
        "--mqtt-port",
        type=int,
        default=MQTT_DEFAULT_PORT,
        help="MQTT broker port",
    )
    parser.add_argument(
        "--mqtt-username",
        type=str,
        default=None,
        help="MQTT username",
    )
    parser.add_argument(
        "--mqtt-password",
        type=str,
        default=None,
        help="MQTT password",
    )
    parser.add_argument(
        "--mqtt-base-topic",
        type=str,
        default=MQTT_DEFAULT_BASE_TOPIC,
        help="MQTT base topic",
    )
    parser.add_argument(
        "--mqtt-client-id",
        type=str,
        default=MQTT_CLIENT_ID,
        help="MQTT client id",
    )
    parser.add_argument(
        "--mqtt-keepalive",
        type=int,
        default=MQTT_DEFAULT_KEEPALIVE,
        help="MQTT keepalive seconds",
    )
    parser.add_argument(
        "--mqtt-status-topic",
        type=str,
        default=None,
        help="MQTT status topic (online/offline retained)",
    )
    parser.add_argument(
        "--mqtt-events-topic",
        type=str,
        default=None,
        help="MQTT events topic (command acks/errors, non-retained)",
    )
    parser.add_argument(
        "--mqtt-heartbeat-seconds",
        type=float,
        default=30.0,
        help="Heartbeat publish interval (0 disables)",
    )
    parser.add_argument(
        "--mqtt-tls",
        action="store_true",
        help="Enable MQTT TLS",
    )
    parser.add_argument(
        "--mqtt-tls-ca",
        type=str,
        default=None,
        help="CA certificate path for TLS (optional)",
    )
    parser.add_argument(
        "--mqtt-tls-cert",
        type=str,
        default=None,
        help="Client certificate path for TLS (optional)",
    )
    parser.add_argument(
        "--mqtt-tls-key",
        type=str,
        default=None,
        help="Client key path for TLS (optional)",
    )
    parser.add_argument(
        "--mqtt-tls-insecure",
        action="store_true",
        help="Disable TLS server hostname verification",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Enable debug logging"
    )

    args = parser.parse_args()

    # Setup logging
    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Create bridge and run
    modbus_config = ModbusConfig(
        port=args.port,
        baudrate=args.baud,
        slave_id=args.slave,
    )

    mqtt_config = MQTTConfig(
        host=args.mqtt_host,
        port=args.mqtt_port,
        base_topic=args.mqtt_base_topic,
        client_id=args.mqtt_client_id,
        keepalive=args.mqtt_keepalive,
        username=args.mqtt_username,
        password=args.mqtt_password,
        status_topic=args.mqtt_status_topic,
        events_topic=args.mqtt_events_topic,
        heartbeat_seconds=args.mqtt_heartbeat_seconds,
        tls=args.mqtt_tls,
        tls_ca=args.mqtt_tls_ca,
        tls_cert=args.mqtt_tls_cert,
        tls_key=args.mqtt_tls_key,
        tls_insecure=args.mqtt_tls_insecure,
    )

    bridge = MQTTRelayBridge(
        modbus_config=modbus_config,
        mqtt_config=mqtt_config,
    )

    # Graceful shutdown
    def signal_handler(sig, frame):
        logger.info("Signal received, stopping...")
        bridge.running = False

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    bridge.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
