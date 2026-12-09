"""Standalone: python render_pdf.py <in.html> <out.pdf> <footer text> [<header text>]"""
import os
import sys
from html import escape
from pathlib import Path

from playwright.sync_api import sync_playwright

# --no-sandbox is only needed inside containers; set CHROMIUM_NO_SANDBOX=1 there.
ARGS = ["--no-sandbox"] if os.getenv("CHROMIUM_NO_SANDBOX") == "1" else []


def main(html_path: str, pdf_path: str, footer: str, header: str = "") -> None:
    html = Path(html_path).read_text(encoding="utf-8")
    footer_html = (
        '<div style="font-size:8px;color:#57606a;width:100%;padding:0 15mm;'
        'display:flex;justify-content:space-between;font-family:sans-serif">'
        f"<span>{escape(footer)}</span>"
        '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>'
    )
    header_html = (
        '<div style="font-size:8px;color:#57606a;width:100%;padding:0 15mm;font-family:sans-serif">'
        f"{escape(header)}</div>"
    )
    with sync_playwright() as p:
        exe = os.getenv("PDF_BROWSER_PATH")
        if exe:
            browser = p.chromium.launch(executable_path=exe, args=ARGS)
        else:
            try:
                browser = p.chromium.launch(args=ARGS)  # after: python -m playwright install chromium
            except Exception:
                browser = p.chromium.launch(channel="chrome")  # the user's installed Google Chrome
        # The HTML is fully self-contained (fonts are embedded), so lock the browser down:
        # no JavaScript, and every network request is refused.
        context = browser.new_context(java_script_enabled=False, accept_downloads=False)
        context.route("**/*", lambda route: route.abort()
                      if not route.request.url.startswith(("data:", "about:")) else route.continue_())
        page = context.new_page()
        page.set_content(html, wait_until="load", timeout=30000)
        page.pdf(
            path=pdf_path,
            format="A4",
            print_background=True,
            margin={"top": "18mm", "bottom": "18mm", "left": "15mm", "right": "15mm"},
            display_header_footer=True,
            header_template=header_html,
            footer_template=footer_html,
        )
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "")