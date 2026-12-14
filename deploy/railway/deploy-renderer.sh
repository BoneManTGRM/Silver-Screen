#!/usr/bin/env bash
set -euo pipefail
unset SILVER_SCREEN_CHARACTER_KEY SILVER_SCREEN_ACCESS_SECRET SILVER_SCREEN_PASSWORD SILVER_SCREEN_PASSWORD_HASH
: "${MODAL_TOKEN_ID:?Set the Modal token ID in Railway Variables}"
: "${MODAL_TOKEN_SECRET:?Set the Modal token secret in Railway Variables}"
modal deploy deploy/modal/worker.py
if ! modal deploy deploy/modal/screenplay.py; then
    echo 'Screenplay writer deployment failed. The video studio will start and can still render.' >&2
fi
