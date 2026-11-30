"""Render docs/guide/guide.html to docs/MedSpan-User-Guide.pdf with headless Chromium."""

from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "guide" / "guide.html"
TARGET = ROOT / "MedSpan-User-Guide.pdf"

FOOTER = """
<div style="font: 8px Inter, sans-serif; color: #64748b; width: 100%; padding: 0 15mm; display: flex; justify-content: space-between;">
  <span>MedSpan prototype · user guide · synthetic data only</span>
  <span><span class="pageNumber"></span> / <span class="totalPages"></span></span>
</div>
"""

with sync_playwright() as p:
    browser = p.chromium.launch(args=["--no-sandbox"])
    page = browser.new_page()
    page.goto(SOURCE.as_uri(), wait_until="networkidle")
    page.pdf(path=str(TARGET), format="A4", print_background=True, display_header_footer=True,
             header_template="<span></span>", footer_template=FOOTER,
             margin={"top": "16mm", "bottom": "18mm", "left": "15mm", "right": "15mm"})
    browser.close()
print(f"Wrote {TARGET}")
