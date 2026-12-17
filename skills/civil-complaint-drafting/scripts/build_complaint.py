#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""소장 DOCX 생성기 (표준 라이브러리만 사용).

  python3 build_complaint.py spec.json 소장.docx          DOCX 생성
  python3 build_complaint.py spec.json 소장.docx --pdf    PDF도 생성(LibreOffice 필요)

쪽 설정은 민사소송규칙 제4조 제2항을 따른다: A4 세로, 여백 위 45mm·좌우 20mm·
아래 30mm, 글자 12pt, 줄간격 1.5줄(DOCX 기준). 명세 항목은 references/spec.md,
완성된 예시는 assets/example_spec.json.

본문의 「[[증거 id]]」는 호증 번호로 바뀌고 입증방법 목록은 그 번호순으로 찍힌다
(scripts/evidence.py). 증거 원본을 잘라 넣는 excerpt 블록에만 Pillow가 필요하다. Pillow가 없으면
검토본은 그 자리에 붉은 확인 표시를 남기고 만들어지며, 제출본은 만들지 않는다.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evidence as evtool  # noqa: E402

# ── 치수 (twip = 1/20pt, 1mm = 56.693twip) ──────────────────────────────
PAGE_W, PAGE_H = 11906, 16838                 # A4 세로
M_TOP, M_BOTTOM, M_SIDE = 2551, 1701, 1134    # 45 / 30 / 20 mm
FOOTER_DIST = 850                             # 쪽 번호는 종이 아래 끝에서 15mm
BODY_W = PAGE_W - 2 * M_SIDE                  # 9638 (170mm)
B, C, D, E = 366, 821, 1243, 1763             # 본문·번호 정렬 격자
T1, T2, T3 = 800, 1600, 2400                  # 당사자 표시·입증방법 탭
TABLE_MAX = BODY_W - 2 * B                    # 표·상자 최대 폭(본문 열 안쪽)
SIG_LEFT = 5200                               # 작성일·서명 줄이 시작하는 위치
RED = "DC0000"
EMU_PER_MM = 36000
NBSP = " "
HANGUL = "가나다라마바사아자차카타파하"
CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"')

# 제출본(final)에 남아 있으면 안 되는 표시
PLACEHOLDER_RE = re.compile(r"【[^】]*】?|】|○○+|◯◯+|OOO|XXX|\?\?\?|TODO|미확인|확인 ?필요|20  \.")
DATE_RE = re.compile(r"(?<!\d)(\d{4})\.[  ]?(\d{1,2})\.[  ]?(\d{1,2})\.")
EXH_RE = re.compile(r"(갑|을)[  ]?제[  ]?(\d+)[  ]?호증(?:의[  ]?(\d+))?")
RATE_RE = re.compile(r"연[ \u00a0](\d+(?:\.\d+)?%)")
TOKEN_RE = re.compile(r"(【[^】]*】|\*\*.+?\*\*)", re.S)


class SpecError(Exception):
    pass


# ── 글자 처리 ───────────────────────────────────────────────────────────
def tidy(text):
    """날짜, 호증 번호, 이율(연 5%)의 빈칸을 줄바꿈 없는 빈칸으로 묶는다(줄 끝에서 갈라지지 않게)."""
    text = DATE_RE.sub(
        lambda m: f"{m.group(1)}.{NBSP}{int(m.group(2))}.{NBSP}{int(m.group(3))}.", text)

    def exhibit(m):
        s = f"{m.group(1)}{NBSP}제{int(m.group(2))}호증"
        if m.group(3):
            s += f"의{NBSP}{int(m.group(3))}"
        return s
    text = EXH_RE.sub(exhibit, text)
    return RATE_RE.sub(lambda m: f"연{NBSP}{m.group(1)}", text)


def run(text, bold=False, size=None, color=None):
    rpr = ""
    if bold:
        rpr += "<w:b/><w:bCs/>"
    if color:
        rpr += f'<w:color w:val="{color}"/>'
    if size:
        rpr += f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
    rpr = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
    body = ""
    for piece in re.split(r"(\t|\n)", text):
        if piece == "\t":
            body += "<w:tab/>"
        elif piece == "\n":
            body += "<w:br/>"
        elif piece:
            body += f'<w:t xml:space="preserve">{escape(piece)}</w:t>'
    return f"<w:r>{rpr}{body}</w:r>" if body else ""


def runs(text, bold=False, size=None, color=None):
    """【 】는 붉은 글씨(확인 사항), **굵게** 는 굵은 글씨로 바꾼다."""
    out = []
    for part in TOKEN_RE.split(tidy(str(text))):
        if not part:
            continue
        if part.startswith("【"):
            out.append(run(part, bold=bold, size=size, color=RED))
        elif part.startswith("**") and len(part) > 4:
            out.append(run(part[2:-2], bold=True, size=size, color=color))
        else:
            out.append(run(part, bold=bold, size=size, color=color))
    return "".join(out)


_EXCERPTS = {}        # 발췌 그림은 한 번만 만든다(PDF용으로 다시 조립할 때 재사용)


class Doc:
    def __init__(self, spec, font=None, exhibits=None):
        self.spec = spec
        self.exhibits = exhibits         # 호증 번호표(evidence.py)
        self.notes = []                  # 만든 뒤 알릴 것
        self.meta = spec.get("meta", {})
        self.font = font or self.meta.get("font") or "바탕"
        ls = float(self.meta.get("line_spacing", 1.5))
        if ls < 1.5:
            raise SpecError("line_spacing은 1.5 이상이어야 합니다(민사소송규칙 제4조 제2항).")
        self.line = int(round(ls * 240))
        self.mode = self.meta.get("mode", "self")
        self.stage = self.meta.get("stage", "review")
        self.filing = self.meta.get("filing", "electronic")
        if self.mode not in ("self", "attorney"):
            raise SpecError('meta.mode는 "self"(당사자 본인 명의) 또는 "attorney"(소송대리인 명의)입니다.')
        if self.stage not in ("review", "final"):
            raise SpecError('meta.stage는 "review"(검토본) 또는 "final"(제출본)입니다.')
        if self.filing not in ("electronic", "paper"):
            raise SpecError('meta.filing은 "electronic"(전자소송) 또는 "paper"(종이 제출)입니다.')
        self.body = []
        self.media = []          # (zip 안 이름, 원본 경로)
        self.counters = [0, 0, 0, 0]
        self.pic_id = 0
        self.base_dir = spec.get("_base_dir", ".")

    # ── 문단 ────────────────────────────────────────────────────────────
    def para(self, content, jc="both", left=0, hanging=0, before=0, after=240,
             keep_next=False, keep_lines=False, tabs=None, page_break=False, line=None):
        ppr = ""
        if keep_next:
            ppr += "<w:keepNext/>"
        if keep_lines:
            ppr += "<w:keepLines/>"
        if page_break:
            ppr += "<w:pageBreakBefore/>"
        if tabs:
            ppr += "<w:tabs>" + "".join(
                f'<w:tab w:val="left" w:pos="{t}"/>' for t in tabs) + "</w:tabs>"
        ppr += (f'<w:spacing w:before="{before}" w:after="{after}" '
                f'w:line="{line or self.line}" w:lineRule="auto"/>')
        if left or hanging:
            ppr += f'<w:ind w:left="{left}"' + (f' w:hanging="{hanging}"' if hanging else "") + "/>"
        ppr += f'<w:jc w:val="{jc}"/>'
        return f"<w:p><w:pPr>{ppr}</w:pPr>{content}</w:p>"

    def add(self, *xml):
        self.body.extend(xml)

    def spacer(self):
        self.add('<w:p><w:pPr><w:spacing w:before="0" w:after="160" w:line="120" '
                 'w:lineRule="exact"/></w:pPr></w:p>')

    def center_title(self, text, size=None, before=360, after=240, page_break=False):
        self.add(self.para(runs(text, bold=True, size=size), jc="center", before=before,
                           after=after, keep_next=True, page_break=page_break))

    # ── 당사자 표시 ─────────────────────────────────────────────────────
    def parties(self):
        p = self.spec.get("parties") or {}
        plaintiffs, defendants = p.get("plaintiffs") or [], p.get("defendants") or []
        if not plaintiffs or not defendants:
            raise SpecError("parties.plaintiffs와 parties.defendants가 각각 1명 이상 있어야 합니다.")
        attorney = p.get("attorney")
        if self.mode == "self" and attorney:
            raise SpecError('본인 명의(meta.mode="self") 소장에는 parties.attorney를 넣지 않습니다.')
        if self.mode == "attorney" and not attorney:
            raise SpecError('소송대리인 명의(meta.mode="attorney")에는 parties.attorney가 필요합니다.')
        self.party_block("원", "고", plaintiffs, first=True)
        if attorney:
            who = "원고들" if len(plaintiffs) > 1 else "원고"
            self.add(self.para(runs(f"{who} {attorney['name_line']}"), left=T2, after=0, jc="left"))
            for ln in attorney.get("lines", []):
                self.add(self.para(runs(ln), left=T2, after=0, jc="left"))
        self.party_block("피", "고", defendants, first=False)

    def party_block(self, a, b, people, first):
        multi = len(people) > 1
        for i, person in enumerate(people):
            if not person.get("name"):
                raise SpecError("당사자마다 name이 있어야 합니다.")
            before = 300 if (i == 0 and not first) else 0
            if multi:
                head = (f"{a}\t{b}\t" if i == 0 else "\t\t") + f"{i + 1}.\t{person['name']}"
                self.add(self.para(runs(head), left=T3, hanging=T3, tabs=[T1, T2, T3],
                                   before=before, after=0, jc="left"))
                indent = T3
            else:
                self.add(self.para(runs(f"{a}\t{b}\t{person['name']}"), left=T2, hanging=T2,
                                   tabs=[T1, T2], before=before, after=0, jc="left"))
                indent = T2
            for ln in person.get("lines", []):
                self.add(self.para(runs(ln), left=indent, after=0, jc="left"))

    # ── 청구취지 ────────────────────────────────────────────────────────
    def claims(self):
        claims = self.spec.get("claims") or []
        if not claims:
            raise SpecError("claims(청구취지 항목)가 비어 있습니다.")
        self.center_title("청  구  취  지", before=480)
        for i, c in enumerate(claims, 1):
            text, sub = (c, []) if isinstance(c, str) else (c.get("text", ""), c.get("sub", []))
            self.add(self.para(runs(f"{i}.\t{text}"), left=B, hanging=B, tabs=[B],
                               after=0 if sub else 120))
            for j, s in enumerate(sub):
                self.add(self.para(runs(f"{HANGUL[j]}.\t{s}"), left=C, hanging=C - B, tabs=[C],
                                   after=120 if j == len(sub) - 1 else 0))
        self.add(self.para(runs(self.spec.get("claims_closing", "라는 판결을 구합니다.")), after=240))

    # ── 청구원인 본문 ───────────────────────────────────────────────────
    def heading(self, level, text):
        self.counters[level] += 1
        for k in range(level + 1, 4):
            self.counters[k] = 0
        n = self.counters[level]
        if level in (1, 3) and n > len(HANGUL):
            raise SpecError("같은 단계의 제목이 14개를 넘습니다. 제목 단계를 나누십시오.")
        num = [f"{n}.", f"{HANGUL[n - 1]}." if level == 1 else "", f"({n})", ""][level]
        if level == 3:
            num = f"({HANGUL[n - 1]})"
        left, hang = [(B, B), (C, C - B), (D, D - C), (E, E - D)][level]
        self.add(self.para(runs(f"{num}\t{text}", bold=True), left=left, hanging=hang, tabs=[left],
                           before=300, after=120, keep_next=True, keep_lines=True, jc="left"))

    def blocks(self, blocks):
        for blk in blocks:
            if not isinstance(blk, dict) or len(blk) == 0:
                raise SpecError(f"본문 블록 형식이 잘못되었습니다: {blk!r}")
            if "h1" in blk:
                self.heading(0, blk["h1"])
            elif "h2" in blk:
                self.heading(1, blk["h2"])
            elif "h3" in blk:
                self.heading(2, blk["h3"])
            elif "h4" in blk:
                self.heading(3, blk["h4"])
            elif "p" in blk:
                self.add(self.para(runs(blk["p"]), left=B))
            elif "list" in blk:
                self.list_block(blk)
            elif "quote" in blk:
                self.quote(blk["quote"])
            elif "table" in blk:
                self.table(blk["table"])
            elif "figure" in blk:
                self.figure(blk["figure"])
            elif "excerpt" in blk:
                self.excerpt(blk["excerpt"])
            elif "center" in blk:
                self.add(self.para(runs(blk["center"]), jc="center"))
            elif "pagebreak" in blk:
                self.add('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
            else:
                raise SpecError(f"알 수 없는 본문 블록입니다: {list(blk)[0]} "
                                "(h1·h2·h3·h4·p·list·quote·table·figure·excerpt·center·pagebreak 중 하나)")

    def list_block(self, blk):
        items, marker = blk["list"], blk.get("marker", "circled")
        for i, item in enumerate(items):
            if marker == "circled":
                if i >= len(CIRCLED):
                    raise SpecError("list 항목은 20개까지입니다.")
                mark = CIRCLED[i]
            elif marker == "dash":
                mark = "-"
            else:
                mark = ""
            last = i == len(items) - 1
            if mark:
                self.add(self.para(runs(f"{mark}\t{item}"), left=C, hanging=C - B, tabs=[C],
                                   after=240 if last else 80))
            else:
                self.add(self.para(runs(item), left=C, after=240 if last else 80))

    # ── 표·상자·그림 ────────────────────────────────────────────────────
    def cell(self, content, width, shade=None, borders=""):
        tcpr = f'<w:tcW w:w="{width}" w:type="dxa"/>{borders}'
        if shade:
            tcpr += f'<w:shd w:val="clear" w:color="auto" w:fill="{shade}"/>'
        tcpr += '<w:vAlign w:val="center"/>'
        return f"<w:tc><w:tcPr>{tcpr}</w:tcPr>{content}</w:tc>"

    def tbl(self, widths, rows, mar=(60, 100), borders=True):
        pr = f'<w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:jc w:val="center"/>'
        if borders:
            pr += "<w:tblBorders>" + "".join(
                f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="000000"/>'
                for s in ("top", "left", "bottom", "right", "insideH", "insideV")) + "</w:tblBorders>"
        pr += '<w:tblLayout w:type="fixed"/>'
        pr += (f'<w:tblCellMar><w:top w:w="{mar[0]}" w:type="dxa"/><w:left w:w="{mar[1]}" w:type="dxa"/>'
               f'<w:bottom w:w="{mar[0]}" w:type="dxa"/><w:right w:w="{mar[1]}" w:type="dxa"/></w:tblCellMar>')
        grid = "<w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>"
        return f"<w:tbl><w:tblPr>{pr}</w:tblPr>{grid}{''.join(rows)}</w:tbl>"

    def table(self, t):
        header, rows = t.get("header"), t.get("rows") or []
        ncol = len(header) if header else (len(rows[0]) if rows else 0)
        if ncol == 0:
            raise SpecError("table에는 header나 rows가 있어야 합니다.")
        for r in rows:
            if len(r) != ncol:
                raise SpecError(f"table의 칸 수가 맞지 않습니다: {r!r}")
        ratios = t.get("widths") or [1] * ncol
        if len(ratios) != ncol:
            raise SpecError("table.widths의 개수가 칸 수와 다릅니다.")
        total = min(TABLE_MAX, int(t.get("width_mm", 999) * 56.693))
        widths = [int(total * r / sum(ratios)) for r in ratios]
        align = t.get("align") or []
        if t.get("caption"):
            self.add(self.para(runs(t["caption"], bold=True), jc="center", after=80, keep_next=True))
        out = []
        keep = bool(t.get("keep", len(rows) <= 15))     # 작은 표는 쪽 경계에서 갈리지 않게 묶는다
        if header:
            cells = "".join(self.cell(self.para(runs(h, bold=True), jc="center", after=0,
                                                keep_next=keep and bool(rows)), w, shade="F2F2F2")
                            for h, w in zip(header, widths))
            out.append(f"<w:tr><w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>{cells}</w:tr>")
        for n, r in enumerate(rows):
            cells = ""
            for k, (val, w) in enumerate(zip(r, widths)):
                val = str(val)
                jc = align[k] if k < len(align) else (
                    "right" if re.fullmatch(r"[\d,.\-]+ ?(원|%|일|개)?", val.strip()) else "left")
                cells += self.cell(self.para(runs(val), jc=jc, after=0,
                                             keep_next=keep and n < len(rows) - 1), w)
            out.append(f"<w:tr><w:trPr><w:cantSplit/></w:trPr>{cells}</w:tr>")
        self.add(self.tbl(widths, out))
        self.spacer()

    def quote(self, text):
        paras = [p for p in str(text).split("\n\n") if p.strip()]
        content = "".join(self.para(runs(p), after=0 if i == len(paras) - 1 else 120)
                          for i, p in enumerate(paras))
        border = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="808080"/>'
                         for s in ("top", "left", "bottom", "right"))
        cell = self.cell(content, TABLE_MAX, borders=f"<w:tcBorders>{border}</w:tcBorders>")
        self.add(self.tbl([TABLE_MAX], [f"<w:tr>{cell}</w:tr>"], mar=(100, 180), borders=False))
        self.spacer()

    def figure(self, f):
        given = f.get("path", "")
        path = evtool.find_file(self.base_dir, given)
        if not path:
            raise SpecError(f"그림 파일이 없습니다: {given if os.path.isabs(given) else os.path.join(self.base_dir, given)}")
        pw, ph, ext = image_size(path)
        width_mm = min(float(f.get("width_mm", 155)), 166.0)
        height_mm = width_mm * ph / pw
        if height_mm > 190:                     # 세로로 긴 그림은 높이 190mm 안으로 줄인다
            width_mm, height_mm = width_mm * 190 / height_mm, 190.0
        cx, cy = int(width_mm * EMU_PER_MM), int(height_mm * EMU_PER_MM)
        self.pic_id += 1
        name = f"image{self.pic_id}.{ext}"
        self.media.append((name, path))
        rid = f"rIdImg{self.pic_id}"
        if f.get("caption"):
            self.add(self.para(runs(f["caption"], bold=True), jc="center", after=80,
                               keep_next=True, keep_lines=True))
        pic = self.para(drawing(rid, self.pic_id, cx, cy, name), jc="center", after=0, line=240)
        b = ('<w:tcBorders><w:top w:val="single" w:sz="3" w:space="0" w:color="000000"/>'
             '<w:left w:val="single" w:sz="3" w:space="0" w:color="000000"/>'
             '<w:bottom w:val="single" w:sz="9" w:space="0" w:color="000000"/>'
             '<w:right w:val="single" w:sz="9" w:space="0" w:color="000000"/></w:tcBorders>')
        w = int(width_mm * 56.693) + 114
        self.add(self.tbl([w], [f"<w:tr><w:trPr><w:cantSplit/></w:trPr>{self.cell(pic, w, borders=b)}</w:tr>"],
                          mar=(57, 57), borders=False))
        self.spacer()

    def excerpt(self, cfg):
        """증거 원본의 한 부분을 잘라 붉은 상자로 표시해 넣는다. 캡션은 「[갑 제N호증 제목 부분]」."""
        if not isinstance(cfg, dict) or not cfg.get("of"):
            raise SpecError('excerpt에는 "of"(증거 id)가 있어야 합니다.')
        if self.exhibits is None:
            raise SpecError("excerpt는 evidence에 파일(files)을 적은 증거에서만 만들 수 있습니다.")
        key = json.dumps(cfg, sort_keys=True, ensure_ascii=False)
        try:
            leaf = self.exhibits.leaf(str(cfg["of"]))
        except evtool.EvidenceError as e:
            raise SpecError(str(e))
        caption = cfg.get("caption")
        if caption is None:
            caption = f"[{leaf.no} {cfg.get('label') or leaf.title}" + (f" {cfg['part']}" if cfg.get("part") else "") + "]"
        try:
            if key not in _EXCERPTS:
                if not _EXCERPTS:
                    _EXCERPTS[""] = tempfile.mkdtemp(prefix="complaint_fig_")
                out = os.path.join(_EXCERPTS[""], f"excerpt{len(_EXCERPTS)}.png")
                _EXCERPTS[key] = (out, evtool.make_excerpt(self.base_dir, leaf, cfg, out))
        except evtool.MissingTool as e:          # 이 환경에서 못 만드는 그림: 자리를 표시해 두고 알린다
            if self.stage == "final":
                raise SpecError(f"발췌 그림 {caption}을(를) 이 환경에서 만들 수 없어 제출본을 만들지 않았습니다 — {e}")
            self.add(self.para(runs(f"【확인: 이 자리에 들어갈 발췌 그림 {caption}을 만들지 못했습니다】"),
                               jc="center", after=240))
            note = (f"발췌 그림 {caption}을(를) 넣지 못하고 그 자리에 확인 표시를 남겼습니다 — {e} "
                    "그림을 만들 수 있는 환경(예: claude.ai)에서 다시 만들면 들어갑니다.")
            if note not in self.notes:
                self.notes.append(note)
            return
        except evtool.EvidenceError as e:
            raise SpecError(str(e))
        path, info = _EXCERPTS[key]
        self.notes += [n for n in info.get("notes", []) if n not in self.notes]
        width = cfg.get("width_mm")
        if not width:                         # 문서는 실제 크기 이내, 휴대전화 캡처는 좁게
            width = min(155.0, info["natural_mm"]) if info["natural_mm"] else (
                100.0 if info["page_ratio"] > 1.7 else 155.0)
        if info["natural_mm"] and float(width) / info["natural_mm"] < 0.6:
            self.notes.append(f"발췌 그림 {caption}이 원문의 {float(width) / info['natural_mm']:.0%} 크기로 줄어 "
                              "글자가 작습니다. 자르는 범위를 줄이십시오.")
        self.figure({"path": path, "caption": caption, "width_mm": width})

    # ── 입증방법·첨부서류·서명 ──────────────────────────────────────────
    def evidence(self):
        ev = self.spec.get("evidence") or []
        self.center_title("입  증  방  법", before=480)
        if not ev:
            self.add(self.para(runs("【입증방법 미정 — 증거를 정리한 뒤 채웁니다】"), left=B))
        for i, e in enumerate(ev):
            self.add(self.para(runs(f"{e['no']}\t{e['title']}"), left=T3, hanging=T3, tabs=[T3],
                               after=240 if i == len(ev) - 1 else 0, jc="left"))

    def attachments(self):
        items = self.spec.get("attachments")
        if items is None:
            items = ["위 입증방법 각 1통"]
            if self.filing == "paper":
                items.append("소장 부본 1통")
        self.center_title("첨  부  서  류", before=360)
        for i, a in enumerate(items, 1):
            self.add(self.para(runs(f"{i}.\t{a}"), left=B, hanging=B, tabs=[B],
                               after=240 if i == len(items) else 0, jc="left", keep_next=True))

    def signature(self):
        date = self.meta.get("date") or "20  .    .    ."
        court = self.meta.get("court") or "【관할 법원】"
        lines = self.spec.get("signature")
        if not lines:
            pl = self.spec["parties"]["plaintiffs"]
            if self.mode == "attorney":
                who = "원고들" if len(pl) > 1 else "원고"
                lines = [f"{who} 소송대리인", self.spec["parties"]["attorney"].get("sign_name", "")]
                lines = [ln for ln in lines if ln]
            else:
                tail = "  (서명 또는 날인)" if self.filing == "paper" else ""
                lines = [f"원고  {p['name']}{tail}" for p in pl]
        self.add(self.para(runs(date), left=SIG_LEFT, before=480, after=120, keep_next=True, jc="left"))
        for ln in lines:
            self.add(self.para(runs(ln), left=SIG_LEFT, after=0, keep_next=True, jc="left"))
        self.add(self.para(runs(f"{court}  귀중", bold=True, size=28), before=600, after=0, jc="left"))

    # ── 조립 ────────────────────────────────────────────────────────────
    def build(self):
        s = self.spec
        if self.stage == "review":
            self.add(self.para(runs("※ 검토본입니다. 붉은 글씨와 【 】 표시는 확인이 필요한 곳입니다. "
                                    "확인한 내용을 반영해 제출본으로 다시 만든 뒤 제출합니다.",
                                    color=RED), after=240, jc="left"))
        self.add(self.para(runs(s.get("title", "소      장"), bold=True, size=32), jc="center", after=480))
        self.parties()
        if not s.get("case_name"):
            raise SpecError("case_name(사건명, 예: 대여금 청구의 소)이 없습니다.")
        self.add(self.para(runs(s["case_name"], bold=True), before=480, after=0, jc="left"))
        self.claims()
        if not s.get("body"):
            raise SpecError("body(청구원인)가 비어 있습니다.")
        self.center_title("청  구  원  인", before=480,
                          page_break=bool(self.meta.get("body_new_page", True)))
        self.blocks(s["body"])
        self.evidence()
        self.attachments()
        self.signature()
        for ap in s.get("appendices") or []:
            self.counters = [0, 0, 0, 0]
            self.center_title(ap.get("title", "별  지"), before=0, after=360, page_break=True)
            self.blocks(ap.get("blocks") or [])
        return self.package()

    def package(self):
        font = escape(self.font, {'"': "&quot;"})
        sect = (f'<w:sectPr><w:footerReference w:type="default" r:id="rIdFooter"/>'
                f'<w:pgSz w:w="{PAGE_W}" w:h="{PAGE_H}"/>'
                f'<w:pgMar w:top="{M_TOP}" w:right="{M_SIDE}" w:bottom="{M_BOTTOM}" w:left="{M_SIDE}" '
                f'w:header="851" w:footer="{FOOTER_DIST}" w:gutter="0"/><w:cols w:space="720"/></w:sectPr>')
        document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<w:document {NS}><w:body>{"".join(self.body)}{sect}</w:body></w:document>')
        styles = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {NS}><w:docDefaults>'
            f'<w:rPrDefault><w:rPr><w:rFonts w:ascii="{font}" w:eastAsia="{font}" w:hAnsi="{font}" w:cs="{font}"/>'
            f'<w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="en-US" w:eastAsia="ko-KR"/></w:rPr></w:rPrDefault>'
            f'<w:pPrDefault><w:pPr><w:wordWrap w:val="1"/><w:autoSpaceDE w:val="0"/><w:autoSpaceDN w:val="0"/>'
            f'<w:spacing w:after="0" w:line="{self.line}" w:lineRule="auto"/>'
            f'<w:jc w:val="both"/></w:pPr></w:pPrDefault></w:docDefaults>'
            f'<w:style w:type="paragraph" w:default="1" w:styleId="a"><w:name w:val="Normal"/><w:qFormat/></w:style>'
            f'<w:style w:type="table" w:default="1" w:styleId="a1"><w:name w:val="Normal Table"/><w:uiPriority w:val="99"/>'
            f'<w:semiHidden/><w:tblPr><w:tblInd w:w="0" w:type="dxa"/><w:tblCellMar><w:top w:w="0" w:type="dxa"/>'
            f'<w:left w:w="108" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/><w:right w:w="108" w:type="dxa"/>'
            f'</w:tblCellMar></w:tblPr></w:style></w:styles>')
        clean = "<w:removePersonalInformation/>" if self.mode == "self" else ""
        settings = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:settings {NS}><w:zoom w:percent="100"/>'
            f'{clean}<w:defaultTabStop w:val="800"/><w:characterSpacingControl w:val="compressPunctuation"/>'
            f'<w:compat><w:compatSetting w:name="compatibilityMode" '
            f'w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat></w:settings>')

        def field(code):
            r = '<w:rPr><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr>'
            return (f'<w:r>{r}<w:fldChar w:fldCharType="begin"/></w:r>'
                    f'<w:r>{r}<w:instrText xml:space="preserve"> {code} </w:instrText></w:r>'
                    f'<w:r>{r}<w:fldChar w:fldCharType="separate"/></w:r><w:r>{r}<w:t>1</w:t></w:r>'
                    f'<w:r>{r}<w:fldChar w:fldCharType="end"/></w:r>')
        footer = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:ftr {NS}><w:p><w:pPr>'
            f'<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/><w:jc w:val="center"/></w:pPr>'
            f'{field("PAGE")}<w:r><w:rPr><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr>'
            f'<w:t xml:space="preserve"> / </w:t></w:r>{field("NUMPAGES")}</w:p></w:ftr>')
        rels = ('<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                'relationships/styles" Target="styles.xml"/>'
                '<Relationship Id="rIdSettings" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                'relationships/settings" Target="settings.xml"/>'
                '<Relationship Id="rIdFooter" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                'relationships/footer" Target="footer1.xml"/>')
        for i, (name, _) in enumerate(self.media, 1):
            rels += (f'<Relationship Id="rIdImg{i}" Type="http://schemas.openxmlformats.org/officeDocument/'
                     f'2006/relationships/image" Target="media/{name}"/>')
        # 문서 속성의 작성자: 본인 명의본에는 작성을 도운 사람의 이름이 남지 않게 당사자 지위만 적는다.
        author = self.meta.get("author") or ("원고" if self.mode == "self" else "원고 소송대리인")
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        core = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>소장</dc:title><dc:creator>{escape(author)}</dc:creator>'
            f'<cp:lastModifiedBy>{escape(author)}</cp:lastModifiedBy>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')
        types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="png" ContentType="image/png"/>'
            '<Default Extension="jpeg" ContentType="image/jpeg"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.document.main+xml"/>'
            '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.styles+xml"/>'
            '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.settings+xml"/>'
            '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.footer+xml"/>'
            '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.'
            'core-properties+xml"/></Types>')
        root = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                'relationships/officeDocument" Target="word/document.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/'
                'metadata/core-properties" Target="docProps/core.xml"/></Relationships>')
        doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    f'{rels}</Relationships>')
        return {"[Content_Types].xml": types, "_rels/.rels": root, "word/document.xml": document,
                "word/styles.xml": styles, "word/settings.xml": settings, "word/footer1.xml": footer,
                "word/_rels/document.xml.rels": doc_rels, "docProps/core.xml": core}


def drawing(rid, idx, cx, cy, name):
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    pic = "http://schemas.openxmlformats.org/drawingml/2006/picture"
    return ('<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
            f'<wp:docPr id="{idx}" name="{escape(name)}"/><wp:cNvGraphicFramePr>'
            f'<a:graphicFrameLocks xmlns:a="{a}" noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            f'<a:graphic xmlns:a="{a}"><a:graphicData uri="{pic}"><pic:pic xmlns:pic="{pic}">'
            f'<pic:nvPicPr><pic:cNvPr id="{idx}" name="{escape(name)}"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData>'
            '</a:graphic></wp:inline></w:drawing></w:r>')


def image_size(path):
    """PNG·JPEG의 (가로 px, 세로 px, 확장자)."""
    with open(path, "rb") as f:
        head = f.read(26)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", head[16:24])
            return w, h, "png"
        if head[:2] == b"\xff\xd8":
            f.seek(2)
            while True:
                byte = f.read(1)
                while byte and byte != b"\xff":
                    byte = f.read(1)
                while byte == b"\xff":
                    byte = f.read(1)
                if not byte:
                    break
                m = byte[0]
                if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                    f.read(3)
                    h, w = struct.unpack(">HH", f.read(4))
                    return w, h, "jpeg"
                if m == 0x01 or 0xD0 <= m <= 0xD9:
                    continue
                seg = f.read(2)
                if len(seg) < 2:
                    break
                f.seek(struct.unpack(">H", seg)[0] - 2, 1)
    raise SpecError(f"그림은 PNG나 JPEG만 넣을 수 있습니다: {path}")


def all_text(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            if k not in ("path", "_base_dir", "files", "find", "of", "id", "evidence"):
                yield from all_text(v)
    elif isinstance(node, list):
        for v in node:
            yield from all_text(v)


def write_docx(parts, media, out_path):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ["[Content_Types].xml", "_rels/.rels"] + sorted(
                k for k in parts if k not in ("[Content_Types].xml", "_rels/.rels")):
            z.writestr(name, parts[name])
        for name, src in media:
            z.write(src, f"word/media/{name}")


def installed_fonts():
    try:
        out = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return set()
    return {f.strip() for line in out.splitlines() for f in line.split(",") if f.strip()}


def to_pdf(spec, docx_path, font, exhibits=None):
    """LibreOffice로 PDF를 만든다. 지정 글꼴이 없으면 설치된 명조 계열로 바꿔 렌더링한다."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        print("PDF 생략: LibreOffice(soffice)가 없습니다. Word에서 PDF로 저장하십시오.")
        return None
    fonts = installed_fonts()
    render_font = font
    if fonts and font not in fonts:
        for cand in ("함초롬바탕", "HCR Batang", "바탕", "Batang", "나눔명조", "NanumMyeongjo",
                     "Noto Serif CJK KR", "Noto Serif KR", "본명조", "UnBatang"):
            if cand in fonts:
                render_font = cand
                break
    tmp = tempfile.mkdtemp(prefix="complaint_pdf_")
    try:
        src = os.path.join(tmp, "render.docx")
        if render_font == font:
            shutil.copy(docx_path, src)
        else:
            d = Doc(spec, font=render_font, exhibits=exhibits)
            write_docx(d.build(), d.media, src)
        cmd = [soffice, f"-env:UserInstallation=file://{tmp}/profile", "--headless", "--norestore",
               "--convert-to", "pdf", "--outdir", tmp, src]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        made = os.path.join(tmp, "render.pdf")
        if not os.path.isfile(made):
            print("PDF 변환 실패:", (res.stderr or res.stdout).strip()[:300])
            return None
        pdf_path = os.path.splitext(docx_path)[0] + ".pdf"
        shutil.copy(made, pdf_path)
        with open(pdf_path, "rb") as f:
            pages = len(re.findall(rb"/Type\s*/Page(?![s\w])", f.read()))
        note = "" if render_font == font else (
            f" — '{font}' 글꼴이 이 환경에 없어 '{render_font}'로 렌더링했습니다. "
            "쪽 나눔은 Word에서 다시 확인하십시오.")
        print(f"PDF: {pdf_path} ({pages}쪽){note}")
        return pdf_path
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description="소장 DOCX 생성기")
    ap.add_argument("spec", help="소장 명세 JSON")
    ap.add_argument("out", help="만들 DOCX 경로")
    ap.add_argument("--pdf", action="store_true", help="PDF도 만든다(LibreOffice 필요)")
    ap.add_argument("--font", help="글꼴 이름(명세의 meta.font보다 우선)")
    args = ap.parse_args()
    try:
        with open(args.spec, encoding="utf-8") as f:
            spec = json.load(f)
        spec["_base_dir"] = os.path.dirname(os.path.abspath(args.spec))
        try:                                   # [[id]] 인용을 호증 번호로 바꾸고 입증방법 목록을 만든다
            spec, exhibits = evtool.apply(spec)
        except evtool.EvidenceError as e:
            raise SpecError(str(e))
        doc = Doc(spec, font=args.font, exhibits=exhibits)
        if doc.stage == "final":
            titles = [e.get("title", "") for e in spec.get("evidence") or []]
            left = sorted({m.group(0)[:40] for t in list(all_text(spec)) + titles
                           for m in PLACEHOLDER_RE.finditer(t)})
            if left or not doc.meta.get("date") or not doc.meta.get("court"):
                raise SpecError("제출본(final)인데 확인 표시·빈칸이 남아 있습니다: "
                                + " / ".join(left + ([] if doc.meta.get("date") else ["작성일(meta.date)"])
                                             + ([] if doc.meta.get("court") else ["법원(meta.court)"]))
                                + " — 사실을 확인해 고친 뒤 다시 만드십시오.")
        parts = doc.build()
        write_docx(parts, doc.media, args.out)
    except SpecError as e:
        print(f"명세 오류: {e}", file=sys.stderr)
        sys.exit(2)
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
        print(f"명세를 읽지 못했습니다: {e!r}", file=sys.stderr)
        sys.exit(2)
    kind = "본인 명의" if doc.mode == "self" else "소송대리인 명의"
    stage = "검토본" if doc.stage == "review" else "제출본"
    print(f"DOCX: {args.out} ({kind}, {stage}, 글꼴 {doc.font}, 줄간격 {doc.line / 240:g}줄)")
    if exhibits.leaves:
        how = "명세에 적힌 번호" if exhibits.fixed else "본문에 처음 인용된 순서"
        print(f"호증: {exhibits.leaves[0].no}부터 {exhibits.leaves[-1].no}까지 {len(exhibits.leaves)}건({how})")
    for note in doc.notes:
        print(f"[주의] {note}")
    if args.pdf:
        to_pdf(spec, args.out, doc.font, exhibits)
    if "" in _EXCERPTS:
        shutil.rmtree(_EXCERPTS[""], ignore_errors=True)


if __name__ == "__main__":
    main()
