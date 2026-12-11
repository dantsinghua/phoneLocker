"""Zero-dependency pure-Python A4 PDF generator for《临时开柜审批表》with enlarged watermark."""

from functools import lru_cache
from pathlib import Path
import re
import struct
import zlib
from zipfile import ZipFile

TEMPLATE_DOCX = Path(__file__).with_name("assets") / "approval-template.docx"

PAGE_W = 595.28  # A4 width in pt
PAGE_H = 841.89  # A4 height in pt
TABLE_W = 444.15  # 8883 twip = 444.15 pt (matches Word template)
COL_WIDTHS = (144.50, 99.85, 112.15, 87.65)  # 2890, 1997, 2243, 1753 twip

TO_UNICODE_CMAP = b"""/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /Adobe-Identity-UCS def
/CMapType 2 def
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
1 beginbfrange
<0000> <FFFF> <0000>
endbfrange
endcmap
CMapName currentdict /CMap defineresource pop
end
end"""


def _clean_text(value):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(value or ""))


def _char_width_em(ch):
    code = ord(ch)
    if code < 128:
        return 0.52
    return 1.0


def _text_width_pt(text, font_size):
    return sum(_char_width_em(c) for c in text) * font_size


def _wrap_lines(text, max_width_pt, font_size):
    text = _clean_text(text)
    if not text:
        return [""]
    lines = []
    token_pattern = re.compile(r"[^、，,;；\s]+[、，,;；\s]*|\s+")
    for raw_para in text.splitlines() or [""]:
        if not raw_para:
            lines.append("")
            continue
        cur = ""
        cur_w = 0.0
        for token in token_pattern.findall(raw_para):
            tw = _text_width_pt(token, font_size)
            if not cur and tw <= max_width_pt:
                cur = token
                cur_w = tw
            elif cur and (cur_w + tw) <= max_width_pt:
                cur += token
                cur_w += tw
            elif tw <= max_width_pt:
                lines.append(cur.rstrip())
                cur = token
                cur_w = tw
            else:
                # Long single token exceeding cell width: break character-by-character
                for ch in token:
                    cw = _char_width_em(ch) * font_size
                    if cur and (cur_w + cw) > max_width_pt:
                        lines.append(cur)
                        cur = ch
                        cur_w = cw
                    else:
                        cur += ch
                        cur_w += cw
        if cur:
            lines.append(cur.rstrip())
    return lines or [""]


def _hex_utf16(text):
    return "<" + text.encode("utf-16-be").hex().upper() + ">"


@lru_cache(maxsize=1)
def _watermark_streams():
    """Extract and decode word/media/approved.png into PDF FlateDecode RGB + Alpha SMask."""
    with ZipFile(TEMPLATE_DOCX) as z:
        png = z.read("word/media/approved.png")
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("Invalid watermark PNG signature")
    pos = 8
    width = height = bit_depth = color_type = 0
    idat = bytearray()
    while pos < len(png):
        length, ctype = struct.unpack(">I4s", png[pos : pos + 8])
        chunk = png[pos + 8 : pos + 8 + length]
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, _ = struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
        pos += 12 + length
    if bit_depth != 8 or color_type != 6:
        raise RuntimeError("Expected 8-bit RGBA watermark PNG")
    raw = zlib.decompress(bytes(idat))
    bpp = 4
    stride = width * bpp
    prev = bytearray(stride)
    rgb = bytearray(width * height * 3)
    alpha = bytearray(width * height)
    src = 0
    rgb_idx = 0
    a_idx = 0
    for _ in range(height):
        ftype = raw[src]
        src += 1
        cur = bytearray(raw[src : src + stride])
        src += stride
        if ftype == 1:  # Sub
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (cur[i] + pr) & 0xFF
        prev = cur
        for px in range(0, stride, 4):
            r, g, b_ch, a_ch = cur[px], cur[px + 1], cur[px + 2], cur[px + 3]
            rgb[rgb_idx] = r
            rgb[rgb_idx + 1] = g
            rgb[rgb_idx + 2] = b_ch
            rgb_idx += 3
            # Slightly boost alpha visibility (1.25x capped) so enlarged watermark is clear on print & screen
            alpha[a_idx] = min(255, int(a_ch * 1.25))
            a_idx += 1
    return width, height, zlib.compress(bytes(rgb), 6), zlib.compress(bytes(alpha), 6)


def render_paper(row):
    """Render a single A4 PDF bytes for an approved order matching《临时开柜审批表》."""
    start = row["start"].replace("-", "/")
    end = row["end"].replace("-", "/")
    date_str = start if start == end else f"{start} 至 {end}"
    people_str = "、".join(row.get("applicantNames") or [])
    floor_val = str(row.get("floor") or "").strip()
    floor_str = (floor_val + " 楼") if floor_val and not floor_val.endswith("楼") else floor_val
    door_str = str(row.get("door") or "")
    take_str = str(row.get("take") or "")
    back_str = str(row.get("back") or "")
    reason_body = str(row.get("reason") or "") + (f" · {row['note']}" if row.get("note") else "")
    reason_str = f"申请原因：{reason_body}"
    approver_str = str(row.get("approverName") or "")
    handler_str = str(row.get("handlerName") or "")

    x0 = (PAGE_W - TABLE_W) / 2.0
    col_x = [x0]
    for w in COL_WIDTHS:
        col_x.append(col_x[-1] + w)

    # Row specifications: list of cells (col_start, col_span, text, align, font_size, min_height)
    row_specs = [
        ([(0, 1, "申请时间：", "center", 12.0), (1, 3, date_str, "center", 11.0)], 29.0, "middle"),
        ([(0, 1, "申请人：", "center", 12.0), (1, 3, people_str, "center", 12.0)], 29.0, "middle"),
        (
            [
                (0, 1, "保管柜楼层：", "center", 12.0),
                (1, 1, floor_str, "center", 12.0),
                (2, 1, "柜门号码：", "center", 12.0),
                (3, 1, door_str, "left", 11.5),
            ],
            29.0,
            "middle",
        ),
        (
            [
                (0, 1, "取设备时间：", "center", 12.0),
                (1, 1, take_str, "center", 11.0),
                (2, 1, "还设备时间：", "center", 12.0),
                (3, 1, back_str, "center", 11.0),
            ],
            29.0,
            "middle",
        ),
        ([(0, 4, reason_str, "left", 12.0)], 213.25, "middle"),
        (
            [
                (0, 1, "申请人签字：", "center", 12.0),
                (1, 1, people_str, "center", 11.5),
                (2, 1, "部门负责人签字：", "left", 12.0),
                (3, 1, approver_str, "center", 12.0),
            ],
            29.0,
            "middle",
        ),
        ([(0, 1, "通讯设备管理员：", "center", 12.0), (1, 3, handler_str, "center", 12.0)], 29.0, "middle"),
    ]

    pad_x = 6.0
    pad_y = 6.0
    prepared_rows = []
    for cells, min_h, valign in row_specs:
        wrapped_cells = []
        needed_h = min_h
        for c_start, c_span, txt, align, fsize in cells:
            cw = col_x[c_start + c_span] - col_x[c_start]
            lines = _wrap_lines(txt, max(20.0, cw - 2 * pad_x), fsize)
            line_h = fsize * 1.38
            cell_h = len(lines) * line_h + 2 * pad_y
            if cell_h > needed_h:
                needed_h = cell_h
            wrapped_cells.append((c_start, c_span, lines, align, fsize, line_h))
        prepared_rows.append((wrapped_cells, needed_h, valign))

    total_table_h = sum(h for _, h, _ in prepared_rows)
    title_y = PAGE_H - 92.0
    table_top = title_y - 24.0
    table_bottom = table_top - total_table_h

    ops = []
    # 1. Draw enlarged centered "已审批" watermark across the table center
    wm_w_pt = 384.0
    wm_h_pt = 174.5
    wm_x = (PAGE_W - wm_w_pt) / 2.0
    wm_y = (table_top + table_bottom) / 2.0 - (wm_h_pt / 2.0)
    ops.append(f"q {wm_w_pt:.2f} 0 0 {wm_h_pt:.2f} {wm_x:.2f} {wm_y:.2f} cm /Im1 Do Q")

    # 2. Title "临时开柜审批表"
    title_text = "临时开柜审批表"
    title_size = 22.0
    title_x = (PAGE_W - _text_width_pt(title_text, title_size)) / 2.0
    ops.append(f"0 0 0 rg BT /F1 {title_size:.2f} Tf {title_x:.2f} {title_y:.2f} Td {_hex_utf16(title_text)} Tj ET")

    # 3. Table borders & cell text
    ops.append("0.75 w 0 0 0 RG")
    cur_top = table_top
    for wrapped_cells, row_h, valign in prepared_rows:
        cur_bot = cur_top - row_h
        for c_start, c_span, lines, align, fsize, line_h in wrapped_cells:
            cx0 = col_x[c_start]
            cw = col_x[c_start + c_span] - cx0
            ops.append(f"{cx0:.2f} {cur_bot:.2f} {cw:.2f} {row_h:.2f} re S")
            block_h = len(lines) * line_h
            if valign == "top":
                first_baseline = cur_top - pad_y - fsize * 0.85
            else:
                first_baseline = cur_bot + (row_h + block_h) / 2.0 - fsize * 0.86
            for idx, line in enumerate(lines):
                if not line:
                    continue
                lw = _text_width_pt(line, fsize)
                if align == "center":
                    tx = cx0 + max(pad_x, (cw - lw) / 2.0)
                else:
                    tx = cx0 + pad_x
                ty = first_baseline - idx * line_h
                ops.append(f"BT /F1 {fsize:.2f} Tf {tx:.2f} {ty:.2f} Td {_hex_utf16(line)} Tj ET")
        cur_top = cur_bot

    content_bytes = "\n".join(ops).encode("ascii")
    content_compressed = zlib.compress(content_bytes, 6)
    wm_px_w, wm_px_h, wm_rgb, wm_alpha = _watermark_streams()

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W:.2f} {PAGE_H:.2f}] "
            f"/Resources << /Font << /F1 4 0 R >> /XObject << /Im1 9 0 R >> >> /Contents 6 0 R >>"
        ).encode("ascii"),
        b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UTF16-H /DescendantFonts [5 0 R] /ToUnicode 7 0 R >>",
        (
            b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
            b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 2 >> "
            b"/FontDescriptor 8 0 R /DW 1000 /W [1 95 500] >>"
        ),
        f"<< /Filter /FlateDecode /Length {len(content_compressed)} >>\nstream\n".encode("ascii")
        + content_compressed
        + b"\nendstream",
        f"<< /Length {len(TO_UNICODE_CMAP)} >>\nstream\n".encode("ascii") + TO_UNICODE_CMAP + b"\nendstream",
        (
            b"<< /Type /FontDescriptor /FontName /STSong-Light /Flags 4 "
            b"/FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 700 /StemV 80 >>"
        ),
        (
            f"<< /Type /XObject /Subtype /Image /Width {wm_px_w} /Height {wm_px_h} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /SMask 10 0 R "
            f"/Filter /FlateDecode /Length {len(wm_rgb)} >>\nstream\n"
        ).encode("ascii")
        + wm_rgb
        + b"\nendstream",
        (
            f"<< /Type /XObject /Subtype /Image /Width {wm_px_w} /Height {wm_px_h} "
            f"/ColorSpace /DeviceGray /BitsPerComponent 8 "
            f"/Filter /FlateDecode /Length {len(wm_alpha)} >>\nstream\n"
        ).encode("ascii")
        + wm_alpha
        + b"\nendstream",
    ]

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for idx, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{idx} 0 obj\n".encode("ascii") + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)
