#!/bin/bash
# Convenience wrapper for development admin CLI
# Usage: ./dev-admin.sh org list
"$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )/admin.sh" "$@"
