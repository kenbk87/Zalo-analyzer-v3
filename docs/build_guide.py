"""Ghép các chương HTML thành một tài liệu A4 và xuất PDF bằng Chrome headless."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GUIDE = ROOT / "guide"
OUT_HTML = ROOT / "huong-dan-xay-dung-zalo-analyzer.html"
OUT_PDF = ROOT / "huong-dan-xay-dung-zalo-analyzer.pdf"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")


def chapter_files() -> list[Path]:
    return sorted(GUIDE.glob("ch*.html"), key=lambda p: int(re.search(r"ch(\d+)", p.name).group(1)))


def build_html() -> Path:
    shell = (GUIDE / "shell.html").read_text(encoding="utf-8")
    parts = []
    files = chapter_files()
    appendix = GUIDE / "phu-luc.html"
    if appendix.is_file():
        files.append(appendix)
    for path in files:
        body = path.read_text(encoding="utf-8").strip()
        parts.append(f"<!-- {path.name} -->\n{body}")
    html = shell.replace("{{CONTENT}}", "\n".join(parts))
    css = (GUIDE / "style.css").read_text(encoding="utf-8")
    js = (GUIDE / "book.js").read_text(encoding="utf-8")
    html = html.replace("<link rel='stylesheet' href='style.css'>", f"<style>\n{css}\n</style>")
    html = html.replace("<script src='book.js'></script>", f"<script>\n{js}\n</script>")
    OUT_HTML.write_text(html, encoding="utf-8")
    return OUT_HTML


def build_pdf(html: Path) -> None:
    if not CHROME.is_file():
        raise SystemExit(f"Không tìm thấy Chrome: {CHROME}")
    profile = tempfile.mkdtemp(prefix="zalo_guide_chrome_")
    try:
        cmd = [
            str(CHROME), "--headless=new", "--disable-gpu", "--no-sandbox",
            "--no-first-run", "--no-default-browser-check",
            f"--user-data-dir={profile}", "--virtual-time-budget=10000",
            "--print-to-pdf=" + str(OUT_PDF), "--no-pdf-header-footer",
            html.resolve().as_uri(),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if proc.returncode != 0 or not OUT_PDF.is_file():
            raise SystemExit("Chrome in PDF thất bại:\n" + proc.stdout[-3000:] + "\n" + proc.stderr[-3000:])
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def page_count(pdf: Path) -> int:
    data = pdf.read_bytes()
    return len(re.findall(rb"/Type\s*/Page(?!s)", data))


if __name__ == "__main__":
    html = build_html()
    build_pdf(html)
    print(f"HTML: {html} ({html.stat().st_size:,} bytes)")
    print(f"PDF:  {OUT_PDF} ({OUT_PDF.stat().st_size:,} bytes, {page_count(OUT_PDF)} trang)")
