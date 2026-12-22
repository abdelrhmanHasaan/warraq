#!/usr/bin/env bash
# Warraq — one command to run the local Arabic document server.
set -euo pipefail
cd "$(dirname "$0")"

PORT="${WARRAQ_PORT:-8765}"
FOLDER="${WARRAQ_FOLDER:-corpus}"

if ! command -v tesseract >/dev/null 2>&1; then
  echo "tesseract is not installed. On Debian/Ubuntu: sudo apt install tesseract-ocr" >&2
  exit 1
fi
if [ ! -f "models/tessdata/ara.traineddata" ]; then
  echo "Arabic OCR model missing at models/tessdata/ara.traineddata" >&2
  exit 1
fi
python3 -c "import pymupdf, PIL, numpy" 2>/dev/null || {
  echo "python packages missing: pip install pymupdf pillow numpy" >&2
  exit 1
}

exec python3 -m warraq serve --folder "$FOLDER" --port "$PORT" "$@"
