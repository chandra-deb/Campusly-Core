#!/bin/sh
# Rebuild the print-ready HTML and PDF from the verified report draft.
# Run from the repository root. No network access is needed for the HTML step
# when the markdown package is already cached by uv.
set -eu

uv run --isolated --no-project --with markdown==3.9 python docs/reports/build/build_report.py
soffice --headless --convert-to pdf --outdir docs/reports/build docs/reports/build/CLOUD_REPORT_DRAFT.html
