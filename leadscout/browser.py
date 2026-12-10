from __future__ import annotations

import os
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service


def make_driver(profile_dir: str | Path, headless: bool = False, language: str = "en-IN"):
    """A normal Chrome with its own profile folder.

    The profile keeps cookies between runs the way an ordinary browser does.
    Selenium 4's built-in Selenium Manager downloads the matching chromedriver.
    """
    opts = Options()
    opts.add_argument(f"--user-data-dir={Path(profile_dir).expanduser().resolve()}")
    opts.add_argument(f"--lang={language}")
    opts.add_argument("--window-size=1366,900")
    if headless:
        opts.add_argument("--headless=new")
    if os.environ.get("CHROME_BIN"):  # set in the Docker image, which uses Debian's Chromium
        opts.binary_location = os.environ["CHROME_BIN"]
        opts.add_argument("--no-sandbox")  # containers lack the kernel features Chrome's sandbox needs
        opts.add_argument("--disable-dev-shm-usage")  # /dev/shm is tiny in containers
        for flag in ("--disable-gpu", "--disable-extensions", "--no-first-run", "--disable-sync", "--mute-audio",
                     "--disable-background-networking", "--disable-default-apps", "--blink-settings=imagesEnabled=false",
                     "--disable-features=Translate,MediaRouter,OptimizationHints"):
            opts.add_argument(flag)  # less work for a small shared CPU
    service = Service(os.environ["CHROMEDRIVER"]) if os.environ.get("CHROMEDRIVER") else None
    driver = webdriver.Chrome(options=opts, service=service)
    driver.set_page_load_timeout(45)
    return driver
