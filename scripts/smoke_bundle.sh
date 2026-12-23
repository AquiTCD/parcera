#!/bin/bash
# Runs smoke_bundle.py on the bundled interpreter and packages (after prepare_sidecar.sh).
set -e

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${ROOT}/ui/resources/bin/python-runtime/bin/python3"
SITE_PACKAGES="${ROOT}/ui/resources/site-packages"

# A copy keeps the run away from the developer's settings, .env and app data.
WORK="$(mktemp -d)"
trap 'rm -r "${WORK}"' EXIT
mkdir "${WORK}/home"
cp -R "${ROOT}/src" "${ROOT}/configs" "${ROOT}/scripts/smoke_bundle.py" "${WORK}/"

cd "${WORK}"
# The dummy key only lets the default LLM client be constructed; nothing is sent.
env -i PATH="/usr/bin:/bin" HOME="${WORK}/home" PYTHONPATH="${SITE_PACKAGES}" \
    PYTHONDONTWRITEBYTECODE=1 GOOGLE_API_KEY="smoke-test-dummy" "${PYTHON}" smoke_bundle.py
