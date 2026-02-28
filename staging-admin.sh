#!/bin/bash
# Convenience wrapper for staging admin CLI
# Usage: ./staging-admin.sh org list
"$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )/admin.sh" --env staging "$@"
