"""Rebuild the developer download after changing the extension. Run from any directory."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

BACKEND = Path(__file__).resolve().parent
SOURCE = BACKEND.parent / "extension"
TARGET = BACKEND / "app" / "assets" / "meet-minute-extension.zip"
# List new public files here when adding extension features.
FILES = (
    "assets/base.css",
    "assets/fonts/dm-sans.LICENSE.txt",
    "assets/fonts/dm-serif-display-latin-400-italic.woff2",
    "assets/fonts/dm-serif-display-latin-400-normal.woff2",
    "assets/fonts/dm-serif-display.LICENSE.txt",
    "assets/fonts/hindi.woff2",
    "assets/fonts/noto-sans-devanagari.LICENSE.txt",
    "assets/fonts/sans.woff2",
    "assets/gsap.min.js",
    "assets/logo.svg",
    "assets/permission.css",
    "assets/plane.svg",
    "background.js",
    "config.js",
    "content.js",
    "icons/icon-128.png",
    "icons/icon-16.png",
    "icons/icon-24.png",
    "icons/icon-32.png",
    "icons/icon-48.png",
    "manifest.json",
    "offscreen.html",
    "offscreen.js",
    "permission.html",
    "permission.js",
    "popup.css",
    "popup.html",
    "popup.js",
)

def build():
    for name in FILES:
        if not (SOURCE / name).is_file():
            raise FileNotFoundError(SOURCE / name)
    temp = TARGET.with_suffix(".zip.tmp")
    try:
        with ZipFile(temp, "w", ZIP_DEFLATED, compresslevel=9) as archive:
            for name in FILES:
                archive.write(SOURCE / name, name)
        temp.replace(TARGET)
    finally:
        temp.unlink(missing_ok=True)
    print(f"Created {TARGET} with {len(FILES)} files.")


if __name__ == "__main__":
    build()
