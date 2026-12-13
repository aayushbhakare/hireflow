# Browser Worker

Isolated Playwright environment for browser automation tasks. Kept separate from Django request handling.

## Setup

```bash
python3.13 -m venv browser_worker/.venv
source browser_worker/.venv/bin/activate
pip install -r browser_worker/requirements.txt
playwright install chromium
```

## Verify Setup

```bash
python browser_worker/verify_setup.py
```
