"""Build PDF and scanned versions of a text document for reproducible multimodal checks."""


def _escape(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def text_pdf(lines):
    """A one-page PDF with a real text layer (Helvetica, Latin-1)."""
    body = " ".join(f"({_escape(line)}) Tj T*" for line in lines)
    content = f"BT /F1 11 Tf 60 760 Td 16 TL {body} ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content.encode('latin-1'))} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    output += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    output += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(output)


def scanned_image(lines, size=34):
    """A white page image with the lines drawn on it, as a scanner or phone would produce."""
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.load_default(size=size)
    page = Image.new("RGB", (1240, 120 + len(lines) * int(size * 1.9)), "white")
    draw = ImageDraw.Draw(page)
    for index, line in enumerate(lines):
        draw.text((80, 60 + index * int(size * 1.9)), line, fill="black", font=font)
    return page


def scanned_pdf(lines, path):
    """An image-only PDF (no text layer): the reader must fall back to OCR."""
    scanned_image(lines).save(path, "PDF", resolution=150)


# ----------------------------------------------------------------------------- realistic estimates

def _estimate_layout(garage, meta, parts, totals):
    """(x, y, size, bold, text) runs for an A4 estimate; y from the top in points."""
    runs = [(50, 60, 20, True, garage["name"]), (50, 80, 9, False, garage["address"]), (50, 92, 9, False, garage["contact"]),
            (380, 60, 16, True, "DEVIS DE REPARATION"), *[(380, 80 + 12 * i, 9, False, line) for i, line in enumerate(meta)],
            (50, 190, 10, True, "Designation"), (360, 190, 10, True, "Qte"), (420, 190, 10, True, "Montant")]
    y = 212
    for name, qty, price in parts:
        runs += [(50, y, 10, False, name), (360, y, 10, False, str(qty)), (420, y, 10, False, price)]
        y += 16
    y += 18
    for label, value in totals:
        runs.append((300, y, 11, label.endswith("TTC"), f"{label}: {value}"))
        y += 18
    runs.append((50, 790, 8, False, "Devis valable 30 jours. Document de demonstration synthetique."))
    return runs


def estimate_pdf(garage, meta, parts, totals):
    """A typed estimate with a real text layer (each run is its own text line)."""
    content = []
    for x, y, size, bold, text in _estimate_layout(garage, meta, parts, totals):
        content.append(f"BT /{'F2' if bold else 'F1'} {size} Tf {x} {842 - y} Td ({_escape(text)}) Tj ET")
    content.append("0.6 w 50 640 m 545 640 l S 50 " + str(842 - 198) + " m 545 " + str(842 - 198) + " l S")
    stream = "\n".join(content)
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>",
        f"<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    output += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    output += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(output)


def estimate_scan(garage, meta, parts, totals, path, seed=7):
    """The same estimate as a phone scan: an image-only PDF, slightly rotated, warm paper, noise."""
    import random

    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    scale = 2
    page = Image.new("RGB", (595 * scale, 842 * scale), (246, 243, 236))
    draw = ImageDraw.Draw(page)
    for x, y, size, bold, text in _estimate_layout(garage, meta, parts, totals):
        font = ImageFont.load_default(size=size * scale * (1.08 if bold else 1))
        draw.text((x * scale, (y - size) * scale), text, fill=(25, 25, 30), font=font, stroke_width=1 if bold else 0, stroke_fill=(25, 25, 30))
    draw.line([(50 * scale, 198 * scale), (545 * scale, 198 * scale)], fill=(60, 60, 60), width=2)
    rng = random.Random(seed)
    for _ in range(2500):
        x, y = rng.randrange(page.width), rng.randrange(page.height)
        draw.point((x, y), fill=(200, 195, 185))
    page = page.rotate(0.8, expand=False, fillcolor=(230, 226, 218)).filter(ImageFilter.GaussianBlur(0.6))
    page.save(path, "PDF", resolution=144)
