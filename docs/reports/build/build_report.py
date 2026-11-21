"""Render the verified Cloud report draft into a print-ready HTML file.

Run from the repository root with:
  uv run --isolated --no-project --with markdown==3.9 python docs/reports/build/build_report.py

The HTML is then converted to PDF with LibreOffice (see build.sh). Only local,
committed figure files are used; no network access is needed at build time.
"""

from pathlib import Path
import re
import markdown

ROOT = Path(__file__).resolve().parents[3]
REPORT = ROOT / "docs" / "reports" / "CLOUD_REPORT_DRAFT.md"
OUT = ROOT / "docs" / "reports" / "build" / "CLOUD_REPORT_DRAFT.html"
FIGURES = ROOT / "docs" / "reports" / "figures"

CSS = """
@page { size: A4; margin: 18mm; }
body { font-family: "DejaVu Sans", sans-serif; font-size: 10.5pt; line-height: 1.35; color: #202020; }
h1 { font-size: 18pt; }
h2 { font-size: 13pt; margin-top: 1.6em; }
h3 { font-size: 11pt; }
table { border-collapse: collapse; width: 100%; margin: 0.8em 0; font-size: 9pt; }
th, td { border: 1px solid #888; padding: 4px 6px; vertical-align: top; }
th { background: #f0f0f0; }
img { max-width: 100%; }
figure { margin: 1em 0; page-break-inside: avoid; }
figcaption { font-size: 9pt; color: #444; margin-top: 0.3em; }
.appendix { page-break-before: always; }
.appendix-figure { text-align: center; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 9pt; }
a { color: #1a4f8b; }
"""

DIAGRAMS = [
    (
        "png/print/logical-deployment.png",
        "Figure A1 — Logical deployment: B0 terminates WebSockets in FastAPI, B1 adds one Go process; Redis fanout in both.",
    ),
    (
        "png/print/m1-write-and-reconnect.png",
        "Figure A2 — M1 committed write and reconnect flow.",
    ),
    (
        "png/print/room-lifecycle.png",
        "Figure A3 — Room lifecycle: Exists and Deleted only.",
    ),
    (
        "png/print/m2-outbox-and-subscription.png",
        "Figure A4 — M2 outbox and subscription flow, including the admission recheck after Redis acknowledgement.",
    ),
]


def main() -> None:
    text = REPORT.read_text(encoding="utf-8")
    html = markdown.markdown(
        text,
        extensions=["tables", "fenced_code", "sane_lists"],
        output_format="html5",
    )
    # Point the two measured figures at the local reviewed copies.
    html = html.replace(
        'src="../experiments/m3/results/api_p95_ms.png"',
        'src="../figures/api_p95_ms.png"',
    ).replace(
        'src="../experiments/m3/results/fanout_p95_ms.png"',
        'src="../figures/fanout_p95_ms.png"',
    )
    # The PDF converter ignores CSS max-width, so give every image an explicit width.
    html = re.sub(
        r"<img alt=\"(HTTP send[^\"]*|Acknowledgement[^\"]*)\" src=\"(\.\./figures/[^\"]+)\">",
        r'<img alt="\1" src="\2" width="100%">',
        html,
    )

    appendix = ['<section class="appendix">', "<h2>Appendix A — Committed architecture diagrams</h2>"]
    appendix.append(
        "<p>Rendered from the Mermaid blocks in "
        "<code>docs/engineering/ARCHITECTURE.md</code>. The diagram sources and PNG renders "
        "are kept in <code>docs/reports/figures/</code>; no diagram was redrawn for this report.</p>"
    )
    for path, caption in DIAGRAMS:
        target = FIGURES / path
        if not target.is_file():
            raise SystemExit(f"missing figure: {target}")
        appendix.append(
            f'<div class="appendix-figure"><p><img src="../figures/{path}" '
            f'alt="{caption}" width="100%"/></p><p><b>{caption}</b></p></div>'
        )
    appendix.append("</section>")

    doc = (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\"/>"
        "<title>Cloud Computing Course Report — Living Draft</title>"
        f"<style>{CSS}</style></head><body>\n{html}\n{''.join(appendix)}\n"
        "</body></html>\n"
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(doc, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(doc)} bytes)")


if __name__ == "__main__":
    main()
