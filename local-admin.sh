#!/bin/bash
# Convenience wrapper for local venv admin CLI
# Usage: ./local-admin.sh org list
"$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )/admin.sh" --local "$@"
