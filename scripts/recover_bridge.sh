#!/bin/bash
#
# Recovery/Rollback Script for Jetson Deployment
#
# Use this script to:
# 1. Recover from a failed service (restart + check status)
# 2. Rollback to a previous version if a deployment broke things
# 3. Diagnose bridge health
#
# Run as: sudo ./recover_bridge.sh [action]

set -euo pipefail

SERVICE_NAME="modbusrtu2mqtt"
APP_DIR="/opt/modbusrtu2mqtt"
BACKUP_DIR="${APP_DIR}/backups"
LINK_DIR="${APP_DIR}/current"

ACTION="${1:-status}"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

log_info() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

case "$ACTION" in
    status)
        log_info "Bridge Service Status:"
        systemctl status "$SERVICE_NAME" --no-pager || true
        echo ""
        log_info "Recent Logs (last 30 lines):"
        journalctl -u "$SERVICE_NAME" -n 30 --no-pager || true
        ;;

    restart)
        log_info "Restarting bridge service..."
        systemctl restart "$SERVICE_NAME"
        sleep 2
        if systemctl is-active --quiet "$SERVICE_NAME"; then
            log_info "Service restarted successfully"
            systemctl status "$SERVICE_NAME" --no-pager
        else
            log_error "Service failed to start. Check logs:"
            journalctl -u "$SERVICE_NAME" -n 20 --no-pager
            exit 1
        fi
        ;;

    stop)
        log_info "Stopping bridge service..."
        systemctl stop "$SERVICE_NAME"
        log_info "Service stopped"
        ;;

    start)
        log_info "Starting bridge service..."
        systemctl start "$SERVICE_NAME"
        sleep 2
        if systemctl is-active --quiet "$SERVICE_NAME"; then
            log_info "Service started successfully"
        else
            log_error "Service failed to start"
            exit 1
        fi
        ;;

    check-health)
        log_info "Checking bridge health..."
        echo ""
        
        # Check service status
        if systemctl is-active --quiet "$SERVICE_NAME"; then
            log_info "✓ Service is running"
        else
            log_error "✗ Service is NOT running"
            exit 1
        fi
        
        # Check for recent health alerts in logs
        HEALTH_ALERTS=$(journalctl -u "$SERVICE_NAME" --since "5 minutes ago" | grep -c "silent\|alert" || true)
        if [ "$HEALTH_ALERTS" -gt 0 ]; then
            log_warn "Found $HEALTH_ALERTS health alerts in last 5 minutes:"
            journalctl -u "$SERVICE_NAME" --since "5 minutes ago" | grep "silent\|alert" || true
        else
            log_info "✓ No health alerts in last 5 minutes"
        fi
        
        # Check MQTT connectivity (if mosquitto_sub is available)
        if command -v mosquitto_sub &> /dev/null; then
            MQTT_HOST="${MQTT_HOST:-localhost}"
            MQTT_PORT="${MQTT_PORT:-1883}"
            MQTT_BASE="${MQTT_BASE_TOPIC:-modbus/relay}"
            
            if timeout 3 mosquitto_sub -h "$MQTT_HOST" -p "$MQTT_PORT" \
                -t "${MQTT_BASE}/bridge/status" -C 1 -W 3 &>/dev/null; then
                log_info "✓ MQTT broker is reachable"
            else
                log_warn "✗ Could not reach MQTT broker at $MQTT_HOST:$MQTT_PORT"
            fi
        fi
        ;;

    backup)
        log_info "Creating backup of current version..."
        if [ ! -d "$BACKUP_DIR" ]; then
            mkdir -p "$BACKUP_DIR"
        fi
        
        TIMESTAMP=$(date +%Y%m%d_%H%M%S)
        BACKUP_NAME="backup_${TIMESTAMP}"
        BACKUP_PATH="${BACKUP_DIR}/${BACKUP_NAME}"
        
        # Backup only the .venv and Python files (not __pycache__)
        tar --exclude='__pycache__' --exclude='*.pyc' \
            -czf "${BACKUP_PATH}.tar.gz" \
            -C "$APP_DIR" \
            $(ls -1 "$APP_DIR" | grep -v __pycache__ | grep -v backups)
        
        log_info "Backup created: ${BACKUP_PATH}.tar.gz"
        ;;

    rollback)
        log_info "Rolling back to previous version..."
        
        if [ ! -d "$BACKUP_DIR" ]; then
            log_error "No backup directory found"
            exit 1
        fi
        
        # Find the most recent backup
        LATEST_BACKUP=$(ls -1 "$BACKUP_DIR"/*.tar.gz 2>/dev/null | sort -V | tail -1)
        
        if [ -z "$LATEST_BACKUP" ]; then
            log_error "No backups found in $BACKUP_DIR"
            exit 1
        fi
        
        log_info "Found backup: $LATEST_BACKUP"
        log_info "Stopping service..."
        systemctl stop "$SERVICE_NAME"
        
        log_info "Extracting backup..."
        cd "$APP_DIR"
        tar -xzf "$LATEST_BACKUP"
        
        log_info "Restarting service..."
        systemctl start "$SERVICE_NAME"
        
        sleep 2
        if systemctl is-active --quiet "$SERVICE_NAME"; then
            log_info "Rollback successful"
            systemctl status "$SERVICE_NAME" --no-pager
        else
            log_error "Service failed to start after rollback"
            exit 1
        fi
        ;;

    logs)
        LINES="${2:-50}"
        log_info "Last $LINES lines of bridge logs:"
        journalctl -u "$SERVICE_NAME" -n "$LINES" --no-pager -o short-iso || true
        ;;

    *)
        cat << EOF
Usage: $(basename "$0") [action]

Actions:
  status          Show current service status and recent logs
  start           Start the bridge service
  stop            Stop the bridge service
  restart         Restart the bridge service
  check-health    Check bridge health (MQTT connectivity, alerts)
  backup          Create a backup of the current version
  rollback        Rollback to the most recent backup
  logs [N]        Show last N lines of logs (default: 50)

Examples:
  sudo ./recover_bridge.sh status
  sudo ./recover_bridge.sh restart
  sudo ./recover_bridge.sh check-health
  sudo ./recover_bridge.sh backup
  sudo ./recover_bridge.sh rollback
  sudo ./recover_bridge.sh logs 100

For maritime deployment:
  1. Run 'backup' after each successful deployment
  2. Monitor with 'check-health' periodically
  3. Use 'rollback' if an update causes issues
EOF
        exit 1
        ;;
esac
