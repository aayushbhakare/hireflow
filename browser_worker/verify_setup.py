import sys
from playwright.sync_api import sync_playwright


def main() -> int:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        browser.close()
    print("Playwright Chromium launch check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
