#!/bin/bash
#
# CAMS Admin CLI Helper
# ======================
# This script makes it easier to run the admin CLI by creating a simple alias.
#
# Usage:
#   1. Make this file executable:
#      chmod +x admin.sh
#
#   2. Run commands:
#      ./admin.sh org list
#      ./admin.sh org create "Tech Club"
#      ./admin.sh president assign --org-id 1 --student-email jane@uni.edu
#
#   3. OR create a permanent alias in your shell:
#      echo 'alias admin="$(pwd)/admin.sh"' >> ~/.bashrc
#      source ~/.bashrc
#      admin org list

# Get the directory where this script is located
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Run the CLI with the virtual environment Python
exec "${SCRIPT_DIR}/.venv/bin/python" "${SCRIPT_DIR}/admin_cli.py" "$@"
