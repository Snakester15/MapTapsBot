#!/bin/sh
set -e

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
VENV_DIR="$SCRIPT_DIR/venv"
CONFIG_FILE="$SCRIPT_DIR/config.json"
SERVICE_NAME="mapttapsbot"
INIT_SCRIPT="/etc/init.d/$SERVICE_NAME"
LOG_FILE="/var/log/${SERVICE_NAME}.log"
DEFAULT_PREFIX="!"
DEFAULT_DB="maptap.db"
DEFAULT_CHANNEL_ID="1501065284067397662"

echo "=== MapTap Bot Setup (Alpine + OpenRC) ==="

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is not installed. Run: apk add python3 py3-pip" >&2
    exit 1
fi

echo "[1/5] Setting up Python virtual environment..."
if [ ! -d "$VENV_DIR" ]; then
    python3 -m venv "$VENV_DIR"
fi

echo "[2/5] Installing Python dependencies..."
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -r "$SCRIPT_DIR/requirements.txt"

echo "[3/5] Configuring config.json..."
WRITE_CONFIG=1
if [ -f "$CONFIG_FILE" ]; then
    printf "config.json already exists. Overwrite it? [y/N]: "
    read -r OVERWRITE
    case "$OVERWRITE" in
        [yY]|[yY][eE][sS]) WRITE_CONFIG=1 ;;
        *) WRITE_CONFIG=0 ;;
    esac
fi

if [ "$WRITE_CONFIG" -eq 1 ]; then
    BOT_TOKEN=""
    while [ -z "$BOT_TOKEN" ]; do
        printf "Enter Discord Bot Token: "
        read -r BOT_TOKEN
        if [ -z "$BOT_TOKEN" ]; then
            echo "Bot token cannot be empty."
        fi
    done

    printf "Enter Command Prefix [default: %s]: " "$DEFAULT_PREFIX"
    read -r BOT_PREFIX
    if [ -z "$BOT_PREFIX" ]; then
        BOT_PREFIX="$DEFAULT_PREFIX"
    fi

    ADMIN_ID=""
    while :; do
        printf "Enter Initial Admin Discord User ID (numbers only): "
        read -r ADMIN_ID
        case "$ADMIN_ID" in
            ""|*[!0-9]*)
                echo "Please enter a valid numeric Discord User ID."
                ;;
            *)
                break
                ;;
        esac
    done

    printf "Send unhandled error tracebacks to this admin via DM? [Y/n]: "
    read -r ENABLE_ERROR_DM
    case "$ENABLE_ERROR_DM" in
        [nN]|[nN][oO]) ERROR_DM_FLAG="0" ;;
        *) ERROR_DM_FLAG="1" ;;
    esac

    printf "Enter Daily Leaderboard Channel ID [default: %s]: " "$DEFAULT_CHANNEL_ID"
    read -r CHANNEL_ID
    case "$CHANNEL_ID" in
        "") CHANNEL_ID="$DEFAULT_CHANNEL_ID" ;;
        *[!0-9]*)
            echo "Invalid channel ID; falling back to default $DEFAULT_CHANNEL_ID."
            CHANNEL_ID="$DEFAULT_CHANNEL_ID"
            ;;
    esac

    CFG_TOKEN="$BOT_TOKEN" \
    CFG_PREFIX="$BOT_PREFIX" \
    CFG_DB="$DEFAULT_DB" \
    CFG_CHANNEL_ID="$CHANNEL_ID" \
    CFG_ADMIN_ID="$ADMIN_ID" \
    CFG_ERROR_DM="$ERROR_DM_FLAG" \
    CFG_PATH="$CONFIG_FILE" \
    "$VENV_DIR/bin/python" - <<'EOF'
import json
import os

admin_id = int(os.environ["CFG_ADMIN_ID"])
error_dm_ids = [admin_id] if os.environ["CFG_ERROR_DM"] == "1" else []

config_data = {
    "token": os.environ["CFG_TOKEN"],
    "prefix": os.environ["CFG_PREFIX"],
    "db_file": os.environ["CFG_DB"],
    "daily_channel_id": int(os.environ["CFG_CHANNEL_ID"]),
    "error_dm_ids": error_dm_ids,
    "admin_ids": [admin_id],
}

with open(os.environ["CFG_PATH"], "w", encoding="utf-8") as f:
    json.dump(config_data, f, indent=4)
    f.write("\n")
EOF

    chmod 600 "$CONFIG_FILE"
    echo "Saved $CONFIG_FILE with permissions 600."
fi

echo "[4/5] Preparing update.sh and OpenRC service..."
if [ -f "$SCRIPT_DIR/update.sh" ]; then
    chmod +x "$SCRIPT_DIR/update.sh"
fi

cat <<EOF > "$INIT_SCRIPT"
#!/sbin/openrc-run

name="$SERVICE_NAME"
description="MapTap Discord Bot"
directory="$SCRIPT_DIR"
command="$VENV_DIR/bin/python"
command_args="$SCRIPT_DIR/bot.py"
command_background=true
pidfile="/run/\${RC_SVCNAME}.pid"
output_log="$LOG_FILE"
error_log="$LOG_FILE"

depend() {
    need net
}
EOF

chmod +x "$INIT_SCRIPT"
rc-update add "$SERVICE_NAME" default

echo "[5/5] Setup complete!"
printf "Start %s service now? [Y/n]: " "$SERVICE_NAME"
read -r START_NOW
case "$START_NOW" in
    [nN]|[nN][oO])
        echo "You can start it later with: rc-service $SERVICE_NAME start"
        ;;
    *)
        rc-service "$SERVICE_NAME" restart || rc-service "$SERVICE_NAME" start
        ;;
esac