import json
import subprocess
import sys
from pathlib import Path

import pytest
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]


def run(path, event="hail"):
    return subprocess.run([sys.executable, "-m", "policy_analysis.cli.policy_cli", str(path), event], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def make_pdf(path, lines, blank_first=False):
    fonts = [
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    ]
    font = next((p for p in fonts if p.exists()), None)
    if font is None:
        pytest.skip("Для создания тестового PDF нужен Arial или DejaVu Sans")
    pdfmetrics.registerFont(TTFont("test_font", str(font)))
    doc = canvas.Canvas(str(path))
    if blank_first:
        doc.showPage()
    doc.setFont("test_font", 12)
    for i, line in enumerate(lines):
        doc.drawString(40, 750 - 20 * i, line)
    doc.save()


def test_pdf_to_verdict(tmp_path):
    path = tmp_path / "policy.pdf"
    make_pdf(path, ["2.1. Покрывается ущерб от града. Лимит выплаты 100 000 руб. Франшиза 15 000 руб.", "3.1. Естественный износ не покрывается."], True)
    result = run(path)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["verdict"]["outcome"] == "payout"
    assert data["verdict"]["source"]["page"] == 2
    assert data["verdict"]["quote"] in data["policy"]["pages"][1]["text"]


@pytest.mark.parametrize("mode", ["missing", "broken", "empty", "unknown"])
def test_errors(tmp_path, mode):
    path = tmp_path / "policy.pdf"
    if mode == "broken":
        path.write_text("not a pdf")
    elif mode == "empty":
        make_pdf(path, [])
    elif mode == "unknown":
        make_pdf(path, ["test"])
    result = run(path, "unknown" if mode == "unknown" else "hail")
    assert result.returncode != 0 and result.stderr and not result.stdout
