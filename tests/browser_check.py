"""End-to-end check in a real browser. Not collected by pytest; needs `pip install playwright` and Chrome.

    python tests/browser_check.py http://127.0.0.1:8000 [screenshot folder]

Run it against a throwaway database: it adds data.
"""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main(base: str, shots: Path | None) -> int:
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 900}, timezone_id="Europe/London")
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "422" not in m.text else None)

        def shot(name):
            if shots:
                page.wait_for_timeout(300)
                page.screenshot(path=str(shots / f"{name}.png"))

        page.goto(base)
        page.fill("#say-text", "I have a dynamics report due next Friday, bjj tonight, and I barely understand natural frequency. Sort it out")
        page.keyboard.press("Enter")
        expect(page.locator("#talk")).to_contain_text("What time is")
        shot("e2e_proposal")
        page.fill("#say-text", "8 to 9:30pm")
        page.keyboard.press("Enter")
        expect(page.locator(".plan").last).to_contain_text("BJJ")
        page.locator(".plan").last.get_by_role("button", name="Go ahead").click()
        expect(page.locator("#talk")).to_contain_text("Planned", timeout=20000)
        page.goto(base + "/#/tasks")
        expect(page.locator("main")).to_contain_text("Work on Dynamics report")
        page.goto(base + "/#/practice/bending%20moment")
        expect(page.locator("main form")).to_be_visible()
        page.get_by_role("button", name="Certain").click()
        page.fill("main form input", "1 kN m")
        page.get_by_role("button", name="Check").click()
        expect(page.locator("main")).to_contain_text("Not right")
        expect(page.locator("main")).to_contain_text("Method")
        shot("e2e_quiz")
        page.goto(base + "/#/ask")
        page.fill("textarea[name=question]", "why does the boundary layer separate?")
        page.get_by_role("button", name="Ask", exact=True).click()
        expect(page.locator("main")).to_contain_text("adverse pressure gradient")
        page.locator("textarea[name=expression]").fill("w*L^2/8")
        page.locator("input[name=vars]").fill("w = 5 kN/m, L = 4 m")
        page.get_by_role("button", name="Calculate").click()
        expect(page.locator("main")).to_contain_text("10 kN", timeout=20000)
        shot("e2e_ask")
        page.goto(base + "/#/grades")
        page.get_by_role("button", name="Coursework 1 wing design report").click()
        page.get_by_role("button", name="Break down the work").click()
        expect(page.locator("#modal")).to_contain_text("12 pages")
        shot("e2e_breakdown")
        page.get_by_role("button", name="Create project and tasks").click()
        expect(page.locator("main")).to_contain_text("requirements are done with evidence", timeout=20000)
        shot("e2e_project")
        page.goto(base + "/#/settings")
        page.fill("input[name=domain]", "example.com")
        page.get_by_role("button", name="Add site").click()
        expect(page.locator("main")).to_contain_text("example.com")
        page.fill("input[name=pattern]", "matlab.exe")
        page.get_by_role("button", name="Add label").click()
        expect(page.locator("main")).to_contain_text("matlab.exe")
        shot("e2e_settings")
        page.goto(base + "/#/patterns")
        page.get_by_role("button", name="Log a meal").click()
        page.fill("#modal input[name=a]", "2026-12-01T12:30")
        page.fill("#modal input[name=w]", "lunch")
        page.locator("#modal").get_by_role("button", name="Save").click()
        expect(page.locator("#modal")).to_be_hidden()
        page.keyboard.press("Control+k")
        page.fill("#palette-input", "buckling")
        expect(page.locator("#palette-list")).to_contain_text("Lecture 9 - Buckling")
        page.keyboard.press("Escape")
        page.emulate_media(color_scheme="dark")
        page.goto(base + "/#/plan")
        expect(page.locator(".week")).to_be_visible()
        shot("e2e_dark")
        page.set_viewport_size({"width": 400, "height": 850})
        page.goto(base + "/#/")
        page.reload()
        page.wait_for_selector("main h1")
        assert page.evaluate("document.documentElement.scrollWidth") <= 400, "the page scrolls sideways on a phone"
        shot("e2e_phone")
        browser.close()
    print("errors:", errors or "none")
    return bool(errors)


if __name__ == "__main__":
    folder = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000", folder))
