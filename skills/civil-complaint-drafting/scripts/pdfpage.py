#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pillow 없이 호증 사본의 쪽을 만든다(표준 라이브러리만 사용). evidence.py가 쓴다.

- label_pdf: 호증 번호(「갑 제1호증」)만 그린 작은 PDF 쪽. 글자는 _vendor/label_glyphs.json에
  담아 둔 벡터 도형(Noto Serif KR, SIL OFL 1.1)이라 한글 글꼴이 없는 환경에서도 찍힌다.
- image_pages: JPEG·PNG 사진과 캡처를 A4 쪽에 올린 PDF. JPEG와 대부분의 PNG는 다시 압축하지
  않고 그대로 넣는다. 사진에 적힌 방향(EXIF), 돌리기(rotate), 바로 세우기(straighten)는 그림을
  고치지 않고 PDF의 좌표 변환으로 한다.

가림(mask)과 자르기(crop)는 여기서 하지 않는다. PDF 위에 검은 상자를 덮거나 보이는 범위만 좁히면
원본 그림이 파일 안에 그대로 남아 누구나 꺼낼 수 있기 때문이다. 그런 편집은 Pillow로 그림 자체를
고쳐야 한다(evidence.py).
"""
import json
import math
import os
import struct
import zlib

MM = 72 / 25.4
GLYPHS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_vendor", "label_glyphs.json")
PNG_SIG = b"\x89PNG\r\n\x1a\n"


class Unsupported(Exception):
    """이 모듈로는 만들 수 없는 그림(Pillow가 있어야 한다)."""


# ── 아주 작은 PDF 작성기 ────────────────────────────────────────────────
class _Pdf:
    def __init__(self):
        self.objs = [b"", b""]               # 1: Catalog, 2: Pages
        self.pages = []

    def add(self, body):
        self.objs.append(body)
        return len(self.objs)

    def stream(self, entries, data):
        return self.add(f"<< {entries} /Length {len(data)} >>\nstream\n".encode("latin-1") + data
                        + b"\nendstream")

    def page(self, w, h, content, xobjects=None):
        data = zlib.compress(content.encode("latin-1"), 6)
        cnum = self.stream("/Filter /FlateDecode", data)
        xo = " ".join(f"/{k} {v} 0 R" for k, v in (xobjects or {}).items())
        res = f"<< /XObject << {xo} >> >>" if xo else "<< >>"
        self.pages.append(self.add(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w:.3f} {h:.3f}] /Resources {res} "
            f"/Contents {cnum} 0 R >>".encode("latin-1")))

    def bytes(self):
        self.objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
        kids = " ".join(f"{p} 0 R" for p in self.pages)
        self.objs[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(self.pages)} >>".encode("latin-1")
        out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, body in enumerate(self.objs, 1):
            offsets.append(len(out))
            out += f"{i} 0 obj\n".encode("latin-1") + body + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(self.objs) + 1}\n0000000000 65535 f \n".encode("latin-1")
        for off in offsets:
            out += f"{off:010d} 00000 n \n".encode("latin-1")
        out += (f"trailer\n<< /Size {len(self.objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
                .encode("latin-1"))
        return bytes(out)


# ── 호증 번호 ───────────────────────────────────────────────────────────
_GLYPH_DATA = []


def _glyphs():
    if not _GLYPH_DATA:
        with open(GLYPHS, encoding="utf-8") as f:
            _GLYPH_DATA.append(json.load(f))
    return _GLYPH_DATA[0]


def label_pdf(text, size_pt=12.0, pad_mm=1.0):
    """호증 번호만 그린 한 쪽짜리 PDF(bytes)와 그 쪽의 너비·높이(pt). 흰 바탕에 검은 글자."""
    g = _glyphs()
    s = size_pt / g["units_per_em"]
    x, ink, parts = 0, None, []
    for ch in text.replace("\u00a0", " "):
        gl = g["glyphs"].get(ch)
        if gl is None:
            raise Unsupported(f"호증 번호에 쓸 수 없는 글자가 있습니다: {ch!r}")
        if gl["box"]:
            x0, y0, x1, y1 = gl["box"]
            box = (x + x0, y0, x + x1, y1)
            ink = box if ink is None else (min(ink[0], box[0]), min(ink[1], box[1]),
                                           max(ink[2], box[2]), max(ink[3], box[3]))
            parts.append((x, gl["path"]))
        x += gl["adv"]
    if ink is None:
        raise Unsupported("호증 번호가 비어 있습니다.")
    pad = pad_mm * MM
    w = (ink[2] - ink[0]) * s + 2 * pad
    h = (ink[3] - ink[1]) * s + 2 * pad
    ops = [f"1 g 0 0 {w:.3f} {h:.3f} re f", "0 g"]
    for gx, path in parts:
        ops.append(f"q {s:.6f} 0 0 {s:.6f} {pad + (gx - ink[0]) * s:.3f} {pad - ink[1] * s:.3f} cm {path} f Q")
    doc = _Pdf()
    doc.page(w, h, "\n".join(ops))
    return doc.bytes(), w, h


# ── JPEG ────────────────────────────────────────────────────────────────
def _exif_orientation(tiff):
    """EXIF(TIFF 구조)의 방향 값(1~8). 읽을 수 없으면 1."""
    endian = {b"II": "<", b"MM": ">"}.get(tiff[:2])
    if not endian or len(tiff) < 8:
        return 1
    off = struct.unpack(endian + "I", tiff[4:8])[0]
    if off + 2 > len(tiff):
        return 1
    for k in range(struct.unpack(endian + "H", tiff[off:off + 2])[0]):
        e = off + 2 + 12 * k
        if e + 12 > len(tiff):
            break
        if struct.unpack(endian + "H", tiff[e:e + 2])[0] == 0x0112:
            val = struct.unpack(endian + "H", tiff[e + 8:e + 10])[0]
            return val if 1 <= val <= 8 else 1
    return 1


def _jpeg(data, name):
    """(그림 객체의 사전 항목, 스트림, 너비, 높이, 방향)."""
    i, orient, adobe, size = 2, 1, None, None
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise Unsupported(f"{name}: JPEG 구조를 읽지 못했습니다.")
        while i < len(data) and data[i] == 0xFF:
            i += 1
        marker = data[i]
        i += 1
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            continue
        if marker == 0xD9:
            break
        seglen = struct.unpack(">H", data[i:i + 2])[0]
        seg = data[i + 2:i + seglen]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if marker not in (0xC0, 0xC1, 0xC2):
                raise Unsupported(f"{name}: 이 방식으로 압축된 JPEG(무손실·산술 부호화)는 Pillow가 있어야 다룰 수 있습니다.")
            bits, h, w, comps = seg[0], *struct.unpack(">HH", seg[1:5]), seg[5]
            if bits != 8 or not h or not w or comps not in (1, 3, 4):
                raise Unsupported(f"{name}: 이 JPEG({bits}비트, 성분 {comps}개)는 Pillow가 있어야 다룰 수 있습니다.")
            size = (w, h, comps)
        elif marker == 0xE1 and seg[:6] == b"Exif\x00\x00":
            orient = _exif_orientation(seg[6:])
        elif marker == 0xEE and seg[:5] == b"Adobe" and len(seg) >= 12:
            adobe = seg[11]                  # 색 변환 방식(0: 없음, 1: YCbCr, 2: YCCK)
        if marker == 0xDA:
            break
        i += seglen
    if not size:
        raise Unsupported(f"{name}: JPEG의 크기를 읽지 못했습니다.")
    w, h, comps = size
    space = {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}[comps]
    extra = ""
    if comps == 4 and adobe is not None:
        extra = " /Decode [1 0 1 0 1 0 1 0]"                  # 어도비 CMYK JPEG는 뒤집혀 저장된다
    if comps == 3 and adobe == 0:
        extra = " /DecodeParms << /ColorTransform 0 >>"
    entries = (f"/Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace {space} "
               f"/BitsPerComponent 8 /Filter /DCTDecode{extra}")
    return entries, data, w, h, orient


# ── PNG ─────────────────────────────────────────────────────────────────
def _png_chunks(data, name):
    info = {"idat": [], "plte": None, "trns": None}
    i = 8
    while i + 8 <= len(data):
        n, typ = struct.unpack(">I4s", data[i:i + 8])
        body = data[i + 8:i + 8 + n]
        i += 12 + n
        if typ == b"IHDR":
            (info["w"], info["h"], info["bits"], info["ct"], _cm, _fm,
             info["interlace"]) = struct.unpack(">IIBBBBB", body[:13])
        elif typ == b"PLTE":
            info["plte"] = body
        elif typ == b"tRNS":
            info["trns"] = body
        elif typ == b"IDAT":
            info["idat"].append(body)
        elif typ == b"IEND":
            break
    if "w" not in info or not info["idat"]:
        raise Unsupported(f"{name}: PNG 구조를 읽지 못했습니다.")
    if info["ct"] not in (0, 2, 3, 4, 6):
        raise Unsupported(f"{name}: 알 수 없는 PNG 색 형식입니다.")
    if info["ct"] == 3 and not info["plte"]:
        raise Unsupported(f"{name}: 팔레트가 없는 PNG입니다.")
    return info


_MASKS = {}


def _add_rows(a, b):
    """바이트마다 (a + b) mod 256. 한 줄 전체를 큰 정수 하나로 더한다(바이트 사이 올림을 막는다)."""
    n = len(a)
    if n not in _MASKS:
        hi = int.from_bytes(b"\x80" * n, "big")
        _MASKS[n] = (hi, hi ^ int.from_bytes(b"\xff" * n, "big"))
    hi, lo = _MASKS[n]
    x, y = int.from_bytes(a, "big"), int.from_bytes(b, "big")
    return bytearray((((x & lo) + (y & lo)) ^ ((x ^ y) & hi)).to_bytes(n, "big"))


def _unfilter(info, name):
    """PNG 줄 필터를 풀어 줄마다 바이트 배열로 돌려준다."""
    if info["interlace"]:
        raise Unsupported(f"{name}: 인터레이스 PNG는 Pillow가 있어야 다룰 수 있습니다.")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[info["ct"]]
    bits, w, h = info["bits"], info["w"], info["h"]
    allowed = {0: (1, 2, 4, 8, 16), 3: (1, 2, 4, 8)}.get(info["ct"], (8, 16))
    if bits not in allowed:
        raise Unsupported(f"{name}: PNG 형식(색 {info['ct']}, {bits}비트)을 읽지 못했습니다.")
    bpp = max(1, channels * bits // 8)
    stride = (w * channels * bits + 7) // 8
    try:
        raw = zlib.decompress(b"".join(info["idat"]))
    except zlib.error:
        raise Unsupported(f"{name}: PNG 압축을 풀지 못했습니다.")
    if len(raw) < h * (stride + 1):
        raise Unsupported(f"{name}: PNG 데이터가 모자랍니다.")
    rows, prev, pos = [], bytearray(stride), 0
    for _ in range(h):
        ft = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += stride + 1
        if ft == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif ft == 2:
            line = _add_rows(line, prev)
        elif ft == 3:
            for i in range(bpp):
                line[i] = (line[i] + (prev[i] >> 1)) & 255
            for i in range(bpp, stride):
                line[i] = (line[i] + ((line[i - bpp] + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(bpp):
                line[i] = (line[i] + prev[i]) & 255
            for i in range(bpp, stride):
                a, b, c = line[i - bpp], prev[i], prev[i - bpp]
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 255
        elif ft != 0:
            raise Unsupported(f"{name}: PNG 줄 필터를 읽지 못했습니다.")
        rows.append(line)
        prev = line
    return rows, channels


_UNPACK = {}


def _unpack(row, bits, w):
    """한 바이트에 점이 여럿(1·2·4비트) 든 줄을 한 점에 한 바이트로 편다."""
    if bits not in _UNPACK:
        per, mask = 8 // bits, (1 << bits) - 1
        _UNPACK[bits] = [bytes((v >> (8 - bits * (k + 1))) & mask for k in range(per)) for v in range(256)]
    return bytearray(b"".join(map(_UNPACK[bits].__getitem__, row))[:w])


def _clear_key(row, key):
    """투명 색으로 지정된 점(key와 같은 점)을 흰색으로 바꾼다. 점의 경계에 맞는 것만."""
    px, i = len(key), row.find(key)
    while i != -1:
        if i % px == 0:
            row[i:i + px] = b"\xff" * px
            i = row.find(key, i + px)
        else:
            i = row.find(key, i + 1)
    return row


def _flatten(info, rows, channels, name):
    """투명도를 흰 바탕에 합치고 8비트 회색(L)이나 RGB 줄로 바꾼다. (줄 목록, 성분 수)"""
    ct, w, bits, trns = info["ct"], info["w"], info["bits"], info["trns"]
    if bits < 8:
        rows = [_unpack(r, bits, w) for r in rows]
        if ct == 0:                                      # 회색 1·2·4비트: 0~255로 늘리고 투명 색은 흰색
            key = struct.unpack(">H", trns[:2])[0] if trns and len(trns) >= 2 else None
            table = bytes(255 if v == key else min(255, v * (255 // ((1 << bits) - 1))) for v in range(256))
            return [r.translate(table) for r in rows], 1
    if trns and ct == 0 and len(trns) >= 2:              # 회색 8·16비트의 투명 색
        rows = [_clear_key(r, trns[:2] if bits == 16 else trns[1:2]) for r in rows]
    if trns and ct == 2 and len(trns) >= 6:              # RGB 8·16비트의 투명 색
        key = trns[:6] if bits == 16 else bytes((trns[1], trns[3], trns[5]))
        rows = [_clear_key(r, key) for r in rows]
    if bits == 16:
        rows = [r[0::2] for r in rows]
    if ct == 3:                                          # 팔레트: 색표를 바로 적용(투명도 포함)
        plte = info["plte"]
        alpha = info["trns"] or b""
        tables = [bytearray(256), bytearray(256), bytearray(256)]
        for idx in range(len(plte) // 3):
            a = alpha[idx] if idx < len(alpha) else 255
            for c in range(3):
                v = plte[idx * 3 + c]
                tables[c][idx] = (v * a + 255 * (255 - a) + 127) // 255
        out = []
        for r in rows:
            row = bytearray(3 * w)
            for c in range(3):
                row[c::3] = r.translate(tables[c])
            out.append(row)
        return out, 3
    if ct in (0, 2):
        return rows, channels
    color = channels - 1                                 # 4: 회색+투명도, 6: RGB+투명도
    opaque = b"\xff" * w
    out = []
    for r in rows:
        a = r[color::channels]
        row = bytearray(color * w)
        if a == opaque:
            for c in range(color):
                row[c::color] = r[c::channels]
        else:
            for c in range(color):
                row[c::color] = bytes((v * k + 255 * (255 - k) + 127) // 255
                                      for v, k in zip(r[c::channels], a))
        out.append(row)
    return out, color


def _png(data, name, need_rows):
    """(그림 객체의 사전 항목, 스트림, 너비, 높이, 8비트 줄 목록 또는 None, 줄의 성분 수)."""
    info = _png_chunks(data, name)
    w, h, ct, bits = info["w"], info["h"], info["ct"], info["bits"]
    direct = (not info["interlace"] and not info["trns"]
              and ((ct == 0 and bits <= 8) or (ct == 2 and bits == 8) or ct == 3))
    rows = comps = None
    if not direct or need_rows:
        try:
            rows, channels = _unfilter(info, name)
            rows, comps = _flatten(info, rows, channels, name)
        except Unsupported:
            if not direct:
                raise
            rows = None                                  # 그대로 넣을 수는 있다(줄 분석만 못 함)
    if direct:
        colors = 3 if ct == 2 else 1
        if ct == 3:
            n = len(info["plte"]) // 3
            space = f"[/Indexed /DeviceRGB {n - 1} <{info['plte'][:n * 3].hex()}>]"
        else:
            space = "/DeviceRGB" if ct == 2 else "/DeviceGray"
        entries = (f"/Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace {space} "
                   f"/BitsPerComponent {bits} /Filter /FlateDecode /DecodeParms << /Predictor 15 "
                   f"/Colors {colors} /BitsPerComponent {bits} /Columns {w} >>")
        return entries, b"".join(info["idat"]), w, h, rows, comps
    space = "/DeviceRGB" if comps == 3 else "/DeviceGray"
    entries = (f"/Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace {space} "
               f"/BitsPerComponent 8 /Filter /FlateDecode")
    return entries, zlib.compress(b"".join(rows), 6), w, h, rows, comps


# ── 좌표 변환 ───────────────────────────────────────────────────────────
def _mul(a, b):
    """a∘b (b를 먼저 적용). 행렬은 PDF의 [a b c d e f]."""
    a1, b1, c1, d1, e1, f1 = b
    a2, b2, c2, d2, e2, f2 = a
    return (a2 * a1 + c2 * b1, b2 * a1 + d2 * b1, a2 * c1 + c2 * d1, b2 * c1 + d2 * d1,
            a2 * e1 + c2 * f1 + e2, b2 * e1 + d2 * f1 + f2)


def _cw(deg):
    """시계 방향으로 deg도 돌리기(y가 위로 커지는 좌표)."""
    if deg % 90 == 0:
        k = int(deg // 90) % 4
        cos, sin = (1, 0, -1, 0)[k], (0, 1, 0, -1)[k]
    else:
        cos, sin = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return (cos, -sin, sin, cos, 0, 0)


_ORIENT = {                                    # EXIF 방향 값 → 바로 세우는 변환
    1: (1, 0, 0, 1, 0, 0), 2: (-1, 0, 0, 1, 0, 0), 3: (-1, 0, 0, -1, 0, 0), 4: (1, 0, 0, -1, 0, 0),
    5: (0, -1, -1, 0, 0, 0), 6: (0, -1, 1, 0, 0, 0), 7: (0, 1, 1, 0, 0, 0), 8: (0, 1, -1, 0, 0, 0),
}


def _upright(w, h, orient, rotate, straighten):
    """원본 그림(w×h px)을 바로 세운 뒤의 크기(W, H)와, 그림의 단위 정사각형을 그 좌표로 옮기는 행렬."""
    m = (w, 0, 0, h, 0, 0)
    for step in (_ORIENT[orient], _cw(rotate), _cw(straighten)):
        m = _mul(step, m)
    pts = [(m[0] * u + m[2] * v + m[4], m[1] * u + m[3] * v + m[5]) for u, v in ((0, 0), (1, 0), (0, 1), (1, 1))]
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    x1, y1 = max(p[0] for p in pts), max(p[1] for p in pts)
    return x1 - x0, y1 - y0, _mul((1, 0, 0, 1, -x0, -y0), m)


# ── 긴 캡처 나누기 ──────────────────────────────────────────────────────
def _quiet_cuts(rows, comps, w, h, n):
    """글자를 가로지르지 않는 자르는 행(evidence.split_rows와 같은 방식, 그림을 풀어 본 경우)."""
    window = max(8, round(w * 0.1))
    cuts = []
    for i in range(1, n):
        target = round(h * i / n)
        top, bottom = max(1, target - window), min(h - 1, target + window)
        quiet = [y for y in range(top, bottom) if rows[y] == rows[y][:comps] * w]
        if quiet:
            runs, run = [], [quiet[0]]
            for y in quiet[1:]:
                if y == run[-1] + 1:
                    run.append(y)
                else:
                    runs.append(run)
                    run = [y]
            runs.append(run)
            best = min(runs, key=lambda r: abs((r[0] + r[-1]) / 2 - target))
            cuts.append(best[len(best) // 2])
        else:
            step = max(1, len(rows[0]) // 64)
            spread = {y: max(rows[y][::step]) - min(rows[y][::step]) for y in range(top, bottom)}
            cuts.append(min(spread, key=lambda y: (spread[y], abs(y - target))))
    edges = [0] + cuts + [h]
    return [(a, b) for a, b in zip(edges, edges[1:])]


def _overlap_cuts(w, h, n):
    """그림을 풀어 볼 수 없을 때: 같은 높이로 나누되 경계의 몇 줄이 앞뒤 쪽에 모두 실리게 겹친다."""
    ov = round(w * 0.05)
    edges = [round(h * i / n) for i in range(n + 1)]
    return [(max(0, a - ov), min(h, b + ov)) for a, b in zip(edges, edges[1:])]


def image_pages(path, rotate=0, straighten=0.0, side_mm=10.0, top_mm=16.0, bottom_mm=10.0,
                long_ratio=3.2, slice_ratio=2.0, max_dpi=100):
    """사진·캡처 한 장을 A4 쪽에 올린 PDF(bytes)와 알림 목록. 아주 긴 캡처는 여러 쪽.
    가로로 긴 그림은 가로 용지. 그림은 100dpi보다 크게 늘리지 않는다."""
    name = os.path.basename(path)
    with open(path, "rb") as f:
        data = f.read()
    notes = []
    if data[:2] == b"\xff\xd8":
        entries, stream, w, h, orient = _jpeg(data, name)
        rows = comps = None
    elif data[:8] == PNG_SIG:
        plain = not (rotate % 360) and not straighten
        info_w, info_h = struct.unpack(">II", data[16:24])
        entries, stream, w, h, rows, comps = _png(data, name, need_rows=plain and info_h > info_w * long_ratio)
        orient = 1
    else:
        ext = os.path.splitext(name)[1].upper().lstrip(".") or "이"
        raise Unsupported(f"{name}: {ext} 형식의 그림은 Pillow가 있어야 다룰 수 있습니다. JPG나 PNG로 받으십시오.")
    W, H, m = _upright(w, h, orient, rotate, straighten)
    landscape = W > H * 1.15
    pw, ph = (297.0, 210.0) if landscape else (210.0, 297.0)
    cw, ch = pw - 2 * side_mm, ph - top_mm - bottom_mm
    if H > W * long_ratio:
        n = math.ceil(H / (W * slice_ratio))
        if rows is not None and orient == 1 and not (rotate % 360) and not straighten:
            pieces = _quiet_cuts(rows, comps, w, h, n)
            notes.append(f"긴 그림을 {len(pieces)}쪽으로 나눔")
        else:
            pieces = _overlap_cuts(W, H, n)
            notes.append(f"긴 그림을 {len(pieces)}쪽으로 나눔(쪽 경계의 몇 줄은 앞뒤 쪽에 겹쳐 실음)")
        mm_per_px = min(cw / W, ch / max(b - a for a, b in pieces))
    else:
        pieces = [(0, H)]
        mm_per_px = min(cw / W, ch / H, 25.4 / max_dpi)
    s = mm_per_px * MM
    page_w, page_h = pw * MM, ph * MM
    top = page_h - top_mm * MM
    x0 = (page_w - W * s) / 2
    doc = _Pdf()
    img = doc.stream(entries, stream)
    for a, b in pieces:
        y0 = top - (H - a) * s
        cm = _mul((s, 0, 0, s, x0, y0), m)
        clip = f"{x0:.3f} {top - (b - a) * s:.3f} {W * s:.3f} {(b - a) * s:.3f} re W n" if len(pieces) > 1 else ""
        content = (f"q {clip} " + " ".join(f"{v:.6f}" for v in cm) + " cm /Im0 Do Q").replace("q  ", "q ")
        doc.page(page_w, page_h, content, {"Im0": img})
    return doc.bytes(), notes
