#!/bin/sh
set -e

main() {
    SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
    VENV_DIR="$SCRIPT_DIR/venv"
    VERSION_FILE="$SCRIPT_DIR/VERSION"
    SERVICE_NAME="mapttapsbot"

    cd "$SCRIPT_DIR"

    if [ -f "$VERSION_FILE" ]; then
        CURRENT_VER=$(tr -d ' \t\r\n' < "$VERSION_FILE")
    else
        CURRENT_VER="0.0.0"
    fi

    echo "Current version: $CURRENT_VER"
    echo "Fetching tags from origin..."
    git fetch --tags --force origin

    LATEST_TAG=$(git tag --list 'v*' --sort=-v:refname | head -n 1)
    if [ -z "$LATEST_TAG" ]; then
        echo "No release tags matching 'v*' found on origin."
        return 0
    fi

    echo "Latest GitHub tag: $LATEST_TAG"

    IS_NEWER=$("$VENV_DIR/bin/python" - "$CURRENT_VER" "$LATEST_TAG" <<'EOF'
import re
import sys

def parse_ver(raw: str):
    cleaned = raw.strip().lstrip("vV")
    parts = [int(p) for p in re.findall(r"\d+", cleaned)]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)

cur = parse_ver(sys.argv[1])
latest = parse_ver(sys.argv[2])
print("1" if latest > cur else "0")
EOF
)

    if [ "$IS_NEWER" != "1" ]; then
        echo "Already up to date ($CURRENT_VER)."
        return 0
    fi

    echo "Updating to $LATEST_TAG..."
    git checkout "$LATEST_TAG"

    chmod +x "$SCRIPT_DIR/update.sh"

    echo "Updating Python dependencies..."
    "$VENV_DIR/bin/pip" install -r "$SCRIPT_DIR/requirements.txt"

    echo "Restarting OpenRC service $SERVICE_NAME..."
    if rc-service "$SERVICE_NAME" status >/dev/null 2>&1; then
        rc-service "$SERVICE_NAME" restart
    else
        rc-service "$SERVICE_NAME" start
    fi

    echo "Update to $LATEST_TAG complete!"
}

main "$@"