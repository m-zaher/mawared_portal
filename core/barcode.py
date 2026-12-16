"""توليد باركود Code128 — SVG للمعاينة ورسم مباشر على canvas الـ PDF."""
from reportlab.graphics.barcode.code128 import Code128


def code128_bars(value, *, module=1.7, quiet=14):
    """يعيد (قائمة (x, width) بالقضبان، العرض الكلي) لباركود Code128."""
    barcode = Code128(str(value), barHeight=10, barWidth=module,
                      humanReadable=False, quiet=False)
    barcode.validate()
    barcode.encode()
    barcode.decompose()

    bars = []
    x = float(quiet)
    for char in barcode.decomposed:
        if char.islower():  # مسافة بين القضبان
            x += (ord(char) - ord('a') + 1) * module
        else:  # قضيب بعرض الحرف الكبير
            width = (ord(char) - ord('A') + 1) * module
            bars.append((x, width))
            x += width
    return bars, x + quiet


def code128_svg(value, *, height=34, module=1.7, quiet=14):
    """يعيد سلسلة SVG لباركود Code128 للقيمة (أحرف ASCII printable فقط)."""
    text = str(value)
    bars, width = code128_bars(text, module=module, quiet=quiet)
    inner = ''.join(
        f'<rect x="{x:.2f}" y="0" width="{w:.2f}" height="{height}"/>'
        for x, w in bars)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.2f} {height}" '
        f'width="{width:.2f}" height="{height}" role="img" aria-label="{text}">'
        f'<rect width="{width:.2f}" height="{height}" fill="#fff"/>{inner}</svg>'
    )
