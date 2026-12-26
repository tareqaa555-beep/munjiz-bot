import io, zipfile
from pathlib import Path
from PIL import Image
from pypdf import PdfReader, PdfWriter
import qrcode
from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
import openpyxl

def compress_image(data, max_dim=1600, quality=72):
    im = Image.open(io.BytesIO(data))
    if getattr(im, "is_animated", False):
        im.seek(0)
    if im.mode in ("RGBA", "P", "LA"):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        conv = im.convert("RGBA")
        bg.paste(conv, mask=conv.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    im.thumbnail((max_dim, max_dim))
    out = io.BytesIO()
    im.save(out, format="JPEG", quality=quality, optimize=True)
    return out.getvalue()

def image_to_pdf(data):
    im = Image.open(io.BytesIO(data))
    if im.mode in ("RGBA", "P", "LA"):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        conv = im.convert("RGBA")
        bg.paste(conv, mask=conv.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    out = io.BytesIO()
    im.save(out, format="PDF", resolution=150.0)
    return out.getvalue()

def merge_pdfs(datas):
    w = PdfWriter()
    for d in datas:
        r = PdfReader(io.BytesIO(d))
        for p in r.pages:
            w.add_page(p)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()

def pdf_extract_text(data):
    r = PdfReader(io.BytesIO(data))
    parts = []
    for i, p in enumerate(r.pages, 1):
        t = (p.extract_text() or "").strip()
        if t:
            parts.append(f"--- صفحة {i} ---\n{t}")
    return "\n\n".join(parts).strip()

def docx_extract_text(data):
    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for t in doc.tables:
        for row in t.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts).strip()

def xlsx_analyze(data):
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    lines = [f"📊 الملف: {len(wb.sheetnames)} ورقة عمل"]
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        lines.append(f"\n📄 الورقة: {ws.title} — {len(rows)} صف × {ws.max_column or 0} عمود")
        nonempty = [r for r in rows if any(v is not None and str(v).strip() != "" for v in r)]
        if not nonempty:
            lines.append("(فارغة)")
            continue
        header = [str(v) if v is not None else "" for v in nonempty[0]]
        lines.append("العناوين: " + " | ".join(h for h in header if h)[:400])
        for r in nonempty[1:16]:
            lines.append("• " + " | ".join("" if v is None else str(v) for v in r)[:300])
        if len(nonempty) > 16:
            lines.append(f"... وباقي {len(nonempty)-16} صف")
        # numeric column summaries
        for ci, col in enumerate(header):
            if not col:
                continue
            nums = []
            for r in nonempty[1:]:
                if ci < len(r) and isinstance(r[ci], (int, float)):
                    nums.append(float(r[ci]))
            if len(nums) >= 2:
                lines.append(f"  - عمود «{col}»: مجموع={sum(nums):.2f}، متوسط={sum(nums)/len(nums):.2f}، أقل={min(nums):.2f}، أعلى={max(nums):.2f} ({len(nums)} قيمة)")
    wb.close()
    return "\n".join(lines)[:7000]

def qr_png(data):
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    im = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    out = io.BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()

def _rtl_para(doc, text, bold=False, size=12, color=None, align=WD_ALIGN_PARAGRAPH.RIGHT):
    p = doc.add_paragraph()
    p.alignment = align
    pPr = p._p.get_or_add_pPr()
    bidi = OxmlElement("w:bidi")
    pPr.append(bidi)
    run = p.add_run(text)
    run.bold = bold
    run.font.size = Pt(size)
    run.font.name = "Arial"
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:cs"), "Arial")
    rtl = OxmlElement("w:rtl")
    rPr.append(rtl)
    if color:
        run.font.color.rgb = RGBColor(*color)
    return p

def make_docx(title, text):
    doc = Document()
    _rtl_para(doc, title, bold=True, size=18, color=(18, 36, 59))
    for line in (text or "").splitlines():
        if line.strip():
            _rtl_para(doc, line, size=12)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()

def make_cv_docx(d):
    doc = Document()
    _rtl_para(doc, d.get("name", "الاسم الكامل"), bold=True, size=22, color=(18, 36, 59))
    if d.get("title"):
        _rtl_para(doc, d["title"], bold=True, size=13, color=(185, 138, 46))
    contact = " | ".join(x for x in [d.get("phone"), d.get("email"), d.get("city")] if x)
    if contact:
        _rtl_para(doc, contact, size=10)
    def section(head, body):
        if body and str(body).strip():
            _rtl_para(doc, head, bold=True, size=14, color=(18, 36, 59))
            for line in str(body).splitlines():
                if line.strip():
                    _rtl_para(doc, line.strip(), size=11)
    section("الملخص المهني", d.get("summary"))
    section("الخبرات العملية", d.get("experience"))
    section("التعليم والمؤهلات", d.get("education"))
    section("المهارات", d.get("skills"))
    section("اللغات", d.get("languages"))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
