#!/bin/sh
# Install claude-tools on macOS/Linux:  ./install.sh   (or ./install.sh --all / --uninstall)
exec python3 "$(dirname "$0")/install.py" "$@"
