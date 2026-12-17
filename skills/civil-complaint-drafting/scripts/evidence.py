#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""증거 정리 도구.

받은 자료를 호증 사본으로 편집하고, 번호와 제목을 붙이고, 소장 본문의 인용이
그 번호를 따라가게 한다. 증거는 명세(JSON)의 evidence에 한 번만 적는다.

  python3 evidence.py number spec.json                 번호표(호증 번호·제목·파일 상태)
  python3 evidence.py bundle spec.json -o 증거 --zip 증거자료.zip
                                                       호증 사본 PDF 묶음과 증거목록
  python3 evidence.py table 증거                        증거목록을 사용자에게 줄 표로
  python3 evidence.py grid spec.json 계약서 -o 눈금.png  눈금을 얹은 쪽 그림(좌표를 읽는 용도)
  python3 evidence.py find spec.json 계약서 "잔금"       글자 위치(쪽 기준 %)를 찾는다
  python3 evidence.py cut spec.json 계약서 --crop 8,30,92,52 --box 10,41,90,47 -o 그림.png
                                                       발췌 그림을 따로 만들어 본다
  python3 evidence.py doctor                           이 환경에서 되는 일과 없는 도구

번호 부여와 인용 치환은 표준 라이브러리만 쓴다. PDF를 잇는 pypdf와 호증 번호 글자는
스킬에 들어 있다(_vendor/). 그래서 설치 없이도 JPG·PNG 사진과 캡처, PDF를 호증 사본으로 묶고
번호를 찍는다(돌리기·바로 세우기 포함, pdfpage.py). 그림 자체를 고치는 일(가림·자르기·밝기 고르기,
발췌 그림, PDF 쪽 고치기)과 GIF·BMP·TIFF·WEBP·HEIC에는 Pillow가 있어야 한다. 없으면 그 증거만
건너뛰고 이유를 알린다. PDF 쪽을 그림으로 바꾸는 일에는 poppler의 pdftoppm, PyMuPDF나 pypdfium2가,
문서 파일(DOCX 등)을 PDF로 바꾸는 일에는 LibreOffice가 쓰인다.
"""
import argparse
import atexit
import copy
import datetime
import difflib
import html
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import zipfile

SIDE = "갑"                      # 소장은 원고가 내므로 부호는 "갑"(민사소송규칙 제107조 제2항)
NBSP = " "
ALIAS_RE = re.compile(r"\[\[([^\[\]]+)\]\]")
NO_RE = re.compile(r"(갑|을)\s?제\s?(\d+)\s?호증(?:의\s?(\d+))?")
# 본문을 훑을 때 글로 보지 않는 항목(경로, 좌표, 설정)
SKIP_KEYS = {"path", "files", "widths", "align", "marker", "keep", "width_mm", "_base_dir",
             "crop", "crops", "boxes", "find", "of", "file", "page", "mask", "rotate"}


class EvidenceError(Exception):
    pass


class MissingTool(EvidenceError):
    """이 환경에 없는 도구(Pillow, LibreOffice, 글자 인식 등)가 있어야 하는 일. 명세를 고칠 일이 아니므로
    묶음은 그 증거만 건너뛰고, 소장은 발췌 그림 자리에 확인 표시를 남긴다."""


# ── 번호 부여 ───────────────────────────────────────────────────────────
class Leaf:
    """호증 하나(가지번호가 있으면 가지 하나)."""

    def __init__(self, item, group):
        self.item = item
        self.group = group
        self.title = str(item.get("title") or "").strip()
        self.id = str(item.get("id") or self.title).strip()
        self.key = None            # ("갑", 번호, 가지번호 또는 0)

    @property
    def no(self):
        side, n, sub = self.key
        return f"{side} 제{n}호증" + (f"의 {sub}" if sub else "")

    @property
    def files(self):
        return [f if isinstance(f, dict) else {"path": f} for f in (self.item.get("files") or [])]


class Group:
    """evidence 목록의 한 줄. parts가 있으면 가지번호 묶음."""

    def __init__(self, item):
        self.item = item
        parts = item.get("parts")
        if parts is not None and (not isinstance(parts, list) or not parts):
            raise EvidenceError(f"parts는 가지번호로 묶을 증거의 목록입니다: {item.get('title')!r}")
        self.branched = bool(parts)
        self.leaves = [Leaf(p, self) for p in parts] if parts else [Leaf(item, self)]
        self.id = str(item.get("id") or item.get("title") or "").strip()


class Exhibits:
    def __init__(self, groups, fixed):
        self.groups = groups
        self.fixed = fixed                 # 명세에 번호(no)를 직접 적은 경우
        self.leaves = sorted((lf for g in groups for lf in g.leaves), key=lambda lf: lf.key)
        self.by_id = {}
        self._ambiguous = set()
        self.cited = set()                 # 본문에서 인용된 가지
        self.shown = set()                 # 본문에서 이미 제목과 함께 나온 가지
        explicit = set()
        for g in groups:
            entries = [(lf.id, [lf], bool(lf.item.get("id"))) for lf in g.leaves]
            if g.branched and g.id:
                entries.append((g.id, list(g.leaves), bool(g.item.get("id"))))
            for key, leaves, is_explicit in entries:
                if not key:
                    continue
                if key in self.by_id and self.by_id[key] != leaves:
                    if is_explicit or key in explicit or not fixed:
                        raise EvidenceError(
                            f"증거의 id(또는 제목)가 겹칩니다: {key!r} — 증거마다 다른 id를 붙이십시오.")
                    self._ambiguous.add(key)
                    continue
                self.by_id[key] = leaves
                if is_explicit:
                    explicit.add(key)
        for key in self._ambiguous:
            self.by_id.pop(key, None)

    def lookup(self, key):
        key = key.strip()
        if key not in self.by_id:
            known = ", ".join(self.by_id) or "(없음)"
            raise EvidenceError(f"evidence에 없는 증거를 인용했습니다: [[{key}]] — 쓸 수 있는 id: {known}")
        return self.by_id[key]

    def leaf(self, key):
        """가지 하나를 가리키는 id여야 하는 곳(발췌 그림의 of)에 쓴다."""
        leaves = self.lookup(key)
        if len(leaves) != 1:
            raise EvidenceError(f"{key!r}은(는) 가지번호 묶음입니다. 묶음 안의 증거 하나를 id로 가리키십시오: "
                                + ", ".join(lf.id for lf in leaves))
        return leaves[0]

    def cite(self, inner, caption=False):
        """「[[id]]」 안의 글을 호증 표시로 바꾼다. 본문에 처음 나올 때는 제목까지 붙인다."""
        ids, _, opt = inner.partition("|")
        opt = opt.strip()
        if opt not in ("", "번호", "제목"):
            raise EvidenceError(f"[[{inner}]]: 세로줄 뒤에는 「번호」나 「제목」만 올 수 있습니다.")
        leaves = []
        for raw in ids.split(","):
            if raw.strip():
                leaves += [lf for lf in self.lookup(raw) if lf not in leaves]
        if not leaves:
            raise EvidenceError(f"[[{inner}]]: 증거 id가 비어 있습니다.")
        titled = []
        for lf in leaves:
            titled.append(opt == "제목" or (opt == "" and not caption and lf not in self.shown))
            self.cited.add(lf)
            if not caption:
                self.shown.add(lf)
        if not any(titled):
            return compact(leaves)
        return ", ".join(lf.no + (f" {lf.title}" if t else "") for lf, t in zip(leaves, titled))

    def uncited_ids(self):
        return [lf.id for lf in self.leaves if lf not in self.cited]

    def flat(self):
        """생성기와 점검기가 쓰는 꼴: 번호순으로 편 목록."""
        out = []
        for lf in self.leaves:
            row = {k: v for k, v in lf.item.items() if k != "parts"}
            row.update(no=lf.no, title=lf.title, id=lf.id)
            out.append(row)
        return out


def compact(leaves):
    """번호만 적을 때는 묶어 쓴다: 「갑 제1, 2호증」「갑 제5호증의 1, 2」."""
    segs, i = [], 0
    while i < len(leaves):
        side, n, sub = leaves[i].key
        j = i + 1
        if sub:
            subs = [sub]
            while j < len(leaves) and leaves[j].key[:2] == (side, n) and leaves[j].key[2]:
                subs.append(leaves[j].key[2])
                j += 1
            segs.append(f"{side} 제{n}호증의 " + ", ".join(map(str, subs)))
        else:
            nums = [n]
            while j < len(leaves) and leaves[j].key[0] == side and not leaves[j].key[2]:
                nums.append(leaves[j].key[1])
                j += 1
            segs.append(f"{side} 제" + ", ".join(map(str, nums)) + "호증")
        i = j
    return ", ".join(segs)


def _map(node, fn, of_fn, key=None):
    """본문 블록을 문서 순서대로 훑으며 글마다 fn(글, 캡션 여부)을 적용한다."""
    if isinstance(node, str):
        return fn(node, key == "caption")
    if isinstance(node, list):
        return [_map(v, fn, of_fn, key) for v in node]
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k == "excerpt" and isinstance(v, dict):
                of_fn(v.get("of"))
                out[k] = {kk: (_map(vv, fn, of_fn, kk) if kk not in SKIP_KEYS else vv)
                          for kk, vv in v.items()}
            elif k in SKIP_KEYS:
                out[k] = v
            else:
                out[k] = _map(v, fn, of_fn, k)
        return out
    return node


def _scan(spec, ex):
    """본문을 문서 순서대로 훑어, 처음 인용된 순서의 묶음 목록과 인용된 가지를 돌려준다."""
    seen, cited = [], set()

    def note(leaves):
        for lf in leaves:
            cited.add(lf)
            if lf.group not in seen:
                seen.append(lf.group)

    def fn(text, _caption):
        for m in ALIAS_RE.finditer(text):
            for raw in m.group(1).partition("|")[0].split(","):
                if raw.strip():
                    note(ex.lookup(raw))
        return text

    def of_fn(key):
        if key:
            note(ex.lookup(str(key)))

    for part in ("body", "appendices", "claims"):
        _map(spec.get(part) or [], fn, of_fn)
    return seen, cited


def resolve(spec):
    """evidence 목록에 호증 번호를 매긴다. 번호는 본문에 처음 인용된 순서를 따른다."""
    items = spec.get("evidence") or []
    groups = []
    for item in items:
        if not isinstance(item, dict):
            raise EvidenceError(f"evidence 항목 형식이 잘못되었습니다: {item!r}")
        groups.append(Group(item))
    leaves = [lf for g in groups for lf in g.leaves]
    for lf in leaves:
        if not lf.title:
            raise EvidenceError(f"증거의 제목(title)이 없습니다: {lf.item!r}")
    numbered = [bool(lf.item.get("no")) for lf in leaves]
    if any(numbered) and not all(numbered):
        raise EvidenceError("번호(no)를 직접 적은 증거와 적지 않은 증거가 섞여 있습니다. "
                            "no를 모두 지우면 인용 순서대로 자동으로 매깁니다.")
    fixed = bool(numbered) and all(numbered)
    if fixed:
        for lf in leaves:
            m = NO_RE.fullmatch(str(lf.item["no"]).replace(NBSP, " ").strip())
            if not m:
                raise EvidenceError(f"호증 번호 표기를 '갑 제1호증' 또는 '갑 제1호증의 1' 꼴로 맞추십시오: {lf.item['no']!r}")
            lf.key = (m.group(1), int(m.group(2)), int(m.group(3)) if m.group(3) else 0)
        ex = Exhibits(groups, fixed=True)
        ex.cited = _scan(spec, ex)[1]
        return ex
    for n, g in enumerate(groups, 1):          # 임시 번호(목록 순서) — id 조회에 쓴다
        for i, lf in enumerate(g.leaves, 1):
            lf.key = (SIDE, n, i if g.branched else 0)
    ex = Exhibits(groups, fixed=False)
    seen, cited = _scan(spec, ex)
    if (spec.get("meta") or {}).get("evidence_order") != "listed":
        order = seen + [g for g in groups if g not in seen]
        for n, g in enumerate(order, 1):
            for i, lf in enumerate(g.leaves, 1):
                lf.key = (SIDE, n, i if g.branched else 0)
        ex = Exhibits(order, fixed=False)
    ex.cited = cited
    return ex


def apply(spec):
    """본문의 「[[id]]」를 호증 표시로 바꾼 명세와 번호표를 돌려준다. 받은 명세는 고치지 않는다."""
    ex = resolve(spec)
    out = copy.deepcopy(spec)

    def fn(text, caption):
        return ALIAS_RE.sub(lambda m: ex.cite(m.group(1), caption), text)

    def of_fn(key):
        if key:
            for lf in ex.lookup(str(key)):
                ex.cited.add(lf)

    for part in ("body", "appendices", "claims"):
        if out.get(part):
            out[part] = _map(out[part], fn, of_fn)
    out["evidence"] = ex.flat()
    return out, ex


def file_stem(no, title):
    """증거 파일 이름: 「갑 제1호증_차용증」. 글자·숫자·빈칸과 . _ - 만 남긴다."""
    clean = re.sub(r"\s*[~∼〜]\s*", "-", title)                  # 「10. 15.~11. 3.」의 물결표는 붙임표로
    clean = re.sub(r"[^\w .\-]", " ", clean, flags=re.UNICODE)
    clean = re.sub(r"\s+", " ", clean).strip(" .")
    return f"{no}_{clean}" if clean else no


# ── 파일 편집 ───────────────────────────────────────────────────────────
MM = 72 / 25.4                       # 1mm = 2.83pt
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic", ".heif"}
OFFICE_EXT = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".rtf", ".odt", ".ods",
              ".odp", ".hwp", ".hwpx", ".htm", ".html"}
MEDIA_EXT = {".mp3", ".m4a", ".wma", ".wav", ".aac", ".amr", ".ogg", ".3gp", ".3ga",
             ".mp4", ".mov", ".avi", ".wmv", ".mpg", ".mpeg", ".asf", ".mkv"}
# 전자소송이 받는 멀티미디어 형식과 용량(재판예규 「민사소송 등에서의 전자문서 이용 등에 관한
# 업무처리지침」 제3조, 2025. 11. 24. 시행분): 파일 1개 20MB(멀티미디어 100MB), 전자문서 1건에 붙이는 파일 합계 100MB
MEDIA_OK = {".avi", ".wmv", ".mpg", ".mpeg", ".mp4", ".asf", ".mov", ".wma", ".mp3", ".m4a"}
LIMIT_FILE_MB, LIMIT_MEDIA_MB, LIMIT_TOTAL_MB = 20, 100, 100
MANIFEST = "증거목록.json"
RED_BOX = (220, 0, 0)                # #DC0000
PAGE_SIDE, PAGE_TOP, PAGE_BOTTOM = 10.0, 16.0, 10.0      # 사진을 올리는 A4 쪽의 여백(mm)
LONG_RATIO, SLICE_RATIO = 3.2, 2.0   # 세로가 가로의 3.2배를 넘는 캡처는 가로의 2배 높이로 나눈다
LABEL_PT, LABEL_RIGHT, LABEL_TOP, BAND = 12, 10.0, 6.0, 13.0   # 호증 표시: 글자 크기(pt), 위치(mm)

_TMP = []
_CONVERTED = {}
_FONT = []
_HERE = os.path.dirname(os.path.abspath(__file__))
_VENDOR = os.path.join(_HERE, "_vendor")
NO_PIL = "Pillow가 이 환경에 없습니다"


def _tmpdir():
    if not _TMP:
        _TMP.append(tempfile.mkdtemp(prefix="evidence_"))
        atexit.register(shutil.rmtree, _TMP[0], True)
    return _TMP[0]


def _has_pil():
    try:
        import PIL.Image  # noqa: F401
        return True
    except ImportError:
        return False


def _pil():
    if not _has_pil():
        raise MissingTool(f"그림 자체를 고치는 일(가림·자르기·밝기 고르기·발췌 그림·PDF 쪽 고치기)에는 "
                          f"Pillow가 있어야 합니다. {NO_PIL}.")
    try:                                   # 아이폰 사진(HEIC)은 pillow-heif가 있으면 연다
        import pillow_heif
        pillow_heif.register_heif_opener()
    except Exception:  # noqa: BLE001
        pass
    import PIL
    return PIL


def _pypdf():
    """스킬에 든 pypdf(_vendor/)를 먼저 쓴다. 어느 환경에서나 같은 판으로 돌게 하기 위해서다."""
    if _VENDOR not in sys.path:
        sys.path.insert(0, _VENDOR)
        sys.path.append(os.path.join(_VENDOR, "compat"))   # 파이썬 3.10 이하에서 pypdf가 쓰는 typing_extensions
    try:
        import pypdf
    except ImportError as e:
        raise MissingTool(f"PDF를 다루는 pypdf를 불러오지 못했습니다({e}). 파이썬 3.9 이상이 필요합니다.")
    return pypdf


def _pdfpage():
    """Pillow 없이 그림 쪽과 호증 번호를 만드는 모듈(pdfpage.py)."""
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    import pdfpage
    return pdfpage


def _font_file():
    """호증 표시에 쓸 한글 글꼴 파일을 찾는다(명조 계열 먼저)."""
    if _FONT:
        return _FONT[0]
    prefer = ["Noto Serif CJK KR", "NanumMyeongjo", "나눔명조", "Batang", "바탕", "함초롬바탕",
              "HCR Batang", "AppleMyungjo", "Noto Sans CJK KR", "NanumGothic", "나눔고딕",
              "Malgun Gothic", "맑은 고딕", "Apple SD Gothic Neo"]
    found = []
    try:
        out = subprocess.run(["fc-list", ":lang=ko", "-f", "%{file}|%{index}|%{family}|%{style}\n"],
                             capture_output=True, text=True, timeout=30).stdout
        for line in out.splitlines():
            part = line.split("|")
            if len(part) == 4 and os.path.isfile(part[0]):
                found.append((part[0], int(part[1] or 0), part[2], part[3]))
    except Exception:  # noqa: BLE001
        pass

    def rank(item):
        fam = next((i for i, name in enumerate(prefer) if name in item[2]), len(prefer))
        weight = 0 if re.search(r"Regular|보통", item[3] + item[0]) else (1 if "Medium" in item[3] else 2)
        return fam, weight

    if found:
        best = min(found, key=rank)
        _FONT.append((best[0], best[1]))
        return _FONT[0]
    for path in ("C:/Windows/Fonts/batang.ttc", "C:/Windows/Fonts/malgun.ttf",
                 "/System/Library/Fonts/Supplemental/AppleMyungjo.ttf",
                 "/System/Library/Fonts/AppleSDGothicNeo.ttc", "/Library/Fonts/NanumMyeongjo.ttf"):
        if os.path.isfile(path):
            _FONT.append((path, 0))
            return _FONT[0]
    raise MissingTool("한글 글꼴을 찾지 못했습니다(눈금 그림의 숫자와 발췌 그림의 「(중략)」에 씀).")


def _font(px):
    from PIL import ImageFont
    path, index = _font_file()
    return ImageFont.truetype(path, max(8, int(px)), index=index)


def _kind(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext == ".pdf":
        return "pdf"
    if ext in OFFICE_EXT:
        return "office"
    if ext in MEDIA_EXT:
        return "media"
    raise EvidenceError(f"다룰 수 없는 파일 형식입니다: {os.path.basename(path)} — PDF나 그림 파일로 받으십시오.")


def find_file(base_dir, p):
    """파일의 실제 경로. 없으면 None. 한글 이름이 조합형(NFC)과 분해형(NFD)으로 달리 적혀도 찾는다.
    Mac에서 온 파일 이름은 분해형인 일이 많은데, 리눅스(claude.ai 등)는 둘을 다른 이름으로 본다."""
    full = p if os.path.isabs(p) else os.path.join(base_dir, p)
    if os.path.isfile(full):
        return full
    for form in ("NFC", "NFD"):
        alt = unicodedata.normalize(form, full)
        if os.path.isfile(alt):
            return alt
    parts = os.path.normpath(full).split(os.sep)            # 경로의 일부만 다르게 적힌 경우: 한 단계씩 맞춘다
    cur = os.sep if parts[0] == "" else (parts[0] + os.sep if parts[0].endswith(":") else parts[0])
    for part in parts[1:]:
        nxt = os.path.join(cur, part)
        if not os.path.exists(nxt):
            try:
                names = os.listdir(cur or ".")
            except OSError:
                return None
            want = unicodedata.normalize("NFC", part)
            match = [n for n in names if unicodedata.normalize("NFC", n) == want]
            if not match:
                return None
            nxt = os.path.join(cur, match[0])
        cur = nxt
    return cur if os.path.isfile(cur) else None


def _entry_path(base_dir, entry):
    p = str(entry.get("path") or "")
    if not p:
        raise EvidenceError(f"files 항목에 path가 없습니다: {entry!r}")
    full = find_file(base_dir, p)
    if not full:
        raise EvidenceError(f"증거 파일이 없습니다: {p}")
    return full


def _box(box, what):
    try:
        x0, y0, x1, y1 = (float(v) for v in box)
    except (TypeError, ValueError):
        raise EvidenceError(f"{what}은(는) [왼쪽, 위, 오른쪽, 아래] 네 숫자(쪽 기준 %)입니다: {box!r}")
    x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(100.0, x1), min(100.0, y1)
    if not (x0 < x1 and y0 < y1):
        raise EvidenceError(f"{what}의 범위가 비어 있습니다(왼쪽<오른쪽, 위<아래): {box!r}")
    return x0, y0, x1, y1


def _px(box, size):
    w, h = size
    return (round(box[0] / 100 * w), round(box[1] / 100 * h), round(box[2] / 100 * w), round(box[3] / 100 * h))


def _office_to_pdf(path):
    key = (path, os.path.getmtime(path))
    if key in _CONVERTED:
        return _CONVERTED[key]
    name = os.path.basename(path)
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise MissingTool(f"LibreOffice가 없어 {name}을(를) PDF로 바꾸지 못했습니다. PDF로 저장한 파일을 받으십시오.")
    work = tempfile.mkdtemp(dir=_tmpdir())
    ext = os.path.splitext(path)[1].lower()
    src = os.path.join(work, "src" + ext)
    if ext == ".txt":                      # 글자가 깨지지 않게 UTF-8(BOM)으로 바꿔 넘긴다
        with open(path, "rb") as f:
            raw = f.read()
        for enc in ("utf-8-sig", "utf-8", "cp949", "utf-16"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise EvidenceError(f"글자 인코딩을 알 수 없습니다: {name}")
        with open(src, "w", encoding="utf-8-sig") as f:
            f.write(text)
    else:
        shutil.copy(path, src)
    profile = "file:///" + os.path.join(work, "profile").replace("\\", "/").lstrip("/")
    subprocess.run([soffice, f"-env:UserInstallation={profile}", "--headless", "--norestore",
                    "--convert-to", "pdf", "--outdir", work, src], capture_output=True, timeout=300)
    made = os.path.join(work, "src.pdf")
    if not os.path.isfile(made):
        raise EvidenceError(f"{name}을(를) PDF로 바꾸지 못했습니다. PDF로 저장한 파일을 받으십시오.")
    _CONVERTED[key] = made
    return made


def _reader(path):
    reader = _pypdf().PdfReader(path)
    if reader.is_encrypted:
        try:
            ok = reader.decrypt("")
        except Exception:  # noqa: BLE001
            ok = 0
        if not ok:
            raise EvidenceError(f"암호가 걸린 PDF입니다: {os.path.basename(path)} — 암호를 푼 파일을 받으십시오.")
    return reader


def _page_numbers(text, total, name):
    """「1-3,5」 꼴의 쪽 지정을 쪽 번호 목록으로 바꾼다."""
    if not text:
        return list(range(1, total + 1))
    nums = []
    for part in str(text).replace(" ", "").split(","):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise EvidenceError(f"pages는 「1-3,5」 꼴로 적습니다: {text!r}")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if not (1 <= a <= b <= total):
            raise EvidenceError(f"{name}은(는) {total}쪽입니다. pages를 확인하십시오: {text!r}")
        nums += list(range(a, b + 1))
    return nums


def _raster(path, page_no, dpi):
    """PDF 한 쪽을 그림으로 바꾼다(보이는 영역 기준)."""
    Image = _pil().Image
    exe = shutil.which("pdftoppm")
    if exe:
        work = tempfile.mkdtemp(dir=_tmpdir())
        res = subprocess.run([exe, "-f", str(page_no), "-l", str(page_no), "-r", str(dpi), "-cropbox",
                              "-png", "-singlefile", path, os.path.join(work, "p")],
                             capture_output=True, timeout=600)
        out = os.path.join(work, "p.png")
        if res.returncode == 0 and os.path.isfile(out):
            im = Image.open(out)
            im.load()
            shutil.rmtree(work, ignore_errors=True)
            return im.convert("RGB")
    try:
        import fitz
        pix = fitz.open(path)[page_no - 1].get_pixmap(dpi=dpi)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    except ImportError:
        pass
    try:
        import pypdfium2
        return pypdfium2.PdfDocument(path)[page_no - 1].render(scale=dpi / 72).to_pil().convert("RGB")
    except ImportError:
        pass
    raise MissingTool("PDF 쪽을 그림으로 바꿀 도구(poppler의 pdftoppm, PyMuPDF, pypdfium2)가 이 환경에 없습니다.")


def _edit_image(im, entry, raw=False):
    """돌리기 → 바로 세우기 → 가림 → 자르기 → 밝기 고르기. 좌표는 돌리고 바로 세운 뒤의 쪽 기준 %."""
    PIL = _pil()
    from PIL import ImageDraw, ImageOps
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        flat = PIL.Image.new("RGB", im.size, "white")
        flat.paste(im, mask=im.split()[3])
        im = flat
    else:
        im = im.convert("RGB")
    rot = int(entry.get("rotate") or 0) % 360
    if rot not in (0, 90, 180, 270):
        raise EvidenceError(f"rotate는 90, 180, 270 중 하나입니다(시계 방향): {entry.get('rotate')!r}")
    if rot:
        im = im.rotate(-rot, expand=True)
    tilt = float(entry.get("straighten") or 0)
    if abs(tilt) > 15:
        raise EvidenceError(f"straighten은 기울어진 사진을 바로 세우는 작은 각도(도)입니다: {entry.get('straighten')!r}")
    if tilt:
        im = im.rotate(-tilt, expand=True, resample=PIL.Image.BICUBIC, fillcolor="white")
    if raw:
        return im
    masks = entry.get("mask") or []
    if masks:
        draw = ImageDraw.Draw(im)
        for box in masks:
            draw.rectangle(_px(_box(box, "mask"), im.size), fill="black")
    if entry.get("crop"):
        im = im.crop(_px(_box(entry["crop"], "crop"), im.size))
    if entry.get("enhance"):
        im = ImageOps.autocontrast(im, cutoff=1)
    return im


def _source(base_dir, leaf, file_no):
    entries = leaf.files
    if not entries:
        raise EvidenceError(f"{leaf.id}: files가 없습니다(받은 파일이 없는 증거).")
    if not 1 <= file_no <= len(entries):
        raise EvidenceError(f"{leaf.id}: file은 1부터 {len(entries)}까지입니다.")
    entry = entries[file_no - 1]
    path = _entry_path(base_dir, entry)
    kind = _kind(path)
    if kind == "office":
        path, kind = _office_to_pdf(path), "pdf"
    if kind == "media":
        raise EvidenceError(f"{leaf.id}: 녹음·영상 파일에서는 쪽 그림을 만들 수 없습니다.")
    return entry, path, kind


def page_image(base_dir, leaf, file_no=1, page_no=1, dpi=200, raw=False):
    """증거의 한 쪽을 그림으로 돌려준다. raw=True이면 돌리기만 하고 자르기·가림은 하지 않는다."""
    Image = _pil().Image
    entry, path, kind = _source(base_dir, leaf, file_no)
    info = {"kind": kind, "entry": entry, "path": path, "dpi": None, "src_page": 1}
    if kind == "image":
        im = Image.open(path)
        frames = getattr(im, "n_frames", 1)
        if not 1 <= page_no <= frames:
            raise EvidenceError(f"{leaf.id}: 이 그림은 {frames}쪽입니다.")
        im.seek(page_no - 1)
    else:
        nums = _page_numbers(entry.get("pages"), len(_reader(path).pages), os.path.basename(path))
        if not 1 <= page_no <= len(nums):
            raise EvidenceError(f"{leaf.id}: page는 1부터 {len(nums)}까지입니다.")
        info.update(dpi=dpi, src_page=nums[page_no - 1])
        im = _raster(path, nums[page_no - 1], dpi)
    return _edit_image(im, entry, raw), info


# ── 글자 위치 ───────────────────────────────────────────────────────────
def _pdf_words(path, page_no):
    """글자 정보가 있는 PDF 쪽의 낱말 상자(쪽 기준 %)와 줄 번호."""
    words = []
    exe = shutil.which("pdftotext")
    if exe:
        out = subprocess.run([exe, "-bbox-layout", "-cropbox", "-f", str(page_no), "-l", str(page_no), path, "-"],
                             capture_output=True, text=True, timeout=300).stdout
        m = re.search(r'<page width="([\d.]+)" height="([\d.]+)"', out)
        if m:
            pw, ph = float(m.group(1)), float(m.group(2))
            for n, line in enumerate(re.findall(r"<line [^>]*>(.*?)</line>", out, re.S)):
                for w in re.finditer(r'<word xMin="([-\d.]+)" yMin="([-\d.]+)" xMax="([-\d.]+)" '
                                     r'yMax="([-\d.]+)">(.*?)</word>', line, re.S):
                    x0, y0, x1, y1 = (float(w.group(i)) for i in range(1, 5))
                    words.append((html.unescape(w.group(5)), x0 / pw * 100, y0 / ph * 100,
                                  x1 / pw * 100, y1 / ph * 100, n))
            return words
    try:
        import fitz
        page = fitz.open(path)[page_no - 1]
        pw, ph = page.rect.width, page.rect.height
        return [(w[4], w[0] / pw * 100, w[1] / ph * 100, w[2] / pw * 100, w[3] / ph * 100, (w[5], w[6]))
                for w in page.get_text("words")]
    except ImportError:
        pass
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            page = pdf.pages[page_no - 1]
            pw, ph = float(page.width), float(page.height)
            return [(w["text"], w["x0"] / pw * 100, w["top"] / ph * 100, w["x1"] / pw * 100,
                     w["bottom"] / ph * 100, round(w["top"])) for w in page.extract_words()]
    except ImportError:
        pass
    return words


def _ocr_words(im):
    """그림에서 글자를 읽는다. 문서 사진과 말풍선 캡처는 잘 읽히는 방식이 달라 두 가지로 읽고 나은 쪽을 쓴다."""
    exe = shutil.which("tesseract")
    langs = ""
    if exe:
        langs = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, timeout=60).stdout
    if not exe or "kor" not in langs.split():
        raise MissingTool("그림에서 글자를 찾으려면 tesseract(한국어 kor)가 필요합니다. 없으면 "
                          "`evidence.py grid`로 눈금 그림을 보고 crop·boxes에 좌표를 직접 적으십시오.")
    from PIL import ImageOps
    work = tempfile.mkdtemp(dir=_tmpdir())
    src = os.path.join(work, "p.png")
    ImageOps.autocontrast(im.convert("L")).save(src)       # 색 바탕 위의 글자(말풍선)도 읽히게 흑백으로
    w, h = im.size
    best, best_score = [], -1.0
    for psm in ("3", "6"):                                 # 3: 쪽 구조를 스스로 판단, 6: 한 덩어리의 글
        out = subprocess.run([exe, src, "stdout", "-l", "kor+eng", "--psm", psm, "tsv"],
                             capture_output=True, text=True, timeout=600).stdout
        words, score = [], 0.0
        for row in out.splitlines()[1:]:
            c = row.split("\t")
            if len(c) >= 12 and c[0] == "5" and c[11].strip():
                x, y, bw, bh = int(c[6]), int(c[7]), int(c[8]), int(c[9])
                words.append((c[11].strip(), x / w * 100, y / h * 100, (x + bw) / w * 100, (y + bh) / h * 100,
                              (c[2], c[3], c[4])))
                try:
                    score += max(0.0, float(c[10])) * len(c[11].strip())
                except ValueError:
                    pass
        if score > best_score:
            best, best_score = words, score
    shutil.rmtree(work, ignore_errors=True)
    return best


_WORDS = {}


def page_words(base_dir, leaf, file_no=1, page_no=1):
    """편집을 마친 쪽 기준의 낱말 상자. PDF의 글자 정보를 먼저 쓰고, 없으면 그림에서 읽는다(OCR)."""
    return _words_from(base_dir, leaf, file_no, page_no)[0]


def _words_from(base_dir, leaf, file_no, page_no):
    """(낱말 상자, 출처). 출처는 PDF의 글자 정보면 "pdf", 글자 인식이면 "ocr"."""
    entry, path, kind = _source(base_dir, leaf, file_no)
    key = (path, os.path.getmtime(path), page_no, json.dumps(entry, sort_keys=True, ensure_ascii=False))
    if key not in _WORDS:
        _WORDS[key] = _page_words(base_dir, leaf, file_no, page_no, entry, path, kind)
    return _WORDS[key]


def _page_words(base_dir, leaf, file_no, page_no, entry, path, kind):
    if kind == "pdf" and not (int(entry.get("rotate") or 0) % 360) and not entry.get("straighten"):
        nums = _page_numbers(entry.get("pages"), len(_reader(path).pages), os.path.basename(path))
        if not 1 <= page_no <= len(nums):
            raise EvidenceError(f"{leaf.id}: page는 1부터 {len(nums)}까지입니다.")
        words = _pdf_words(path, nums[page_no - 1])
        if words:
            for mx0, my0, mx1, my1 in (_box(m, "mask") for m in entry.get("mask") or []):   # 가린 곳의 글은 뺀다
                words = [wd for wd in words
                         if not (mx0 <= (wd[1] + wd[3]) / 2 <= mx1 and my0 <= (wd[2] + wd[4]) / 2 <= my1)]
            if entry.get("crop"):
                cx0, cy0, cx1, cy1 = _box(entry["crop"], "crop")
                words = [(t, (x0 - cx0) / (cx1 - cx0) * 100, (y0 - cy0) / (cy1 - cy0) * 100,
                          (x1 - cx0) / (cx1 - cx0) * 100, (y1 - cy0) / (cy1 - cy0) * 100, ln)
                         for t, x0, y0, x1, y1, ln in words
                         if cx0 <= (x0 + x1) / 2 <= cx1 and cy0 <= (y0 + y1) / 2 <= cy1]
            return words, "pdf"
    return _ocr_words(page_image(base_dir, leaf, file_no, page_no)[0]), "ocr"


def locate(base_dir, leaf, query, file_no=1, page_no=1):
    """문구가 있는 자리를 모두 돌려준다: [{"box": [왼쪽, 위, 오른쪽, 아래](쪽 기준 %), "text": 그 자리의 글,
    "exact": 글자가 똑같은지}]. 빈칸은 무시한다. 사진·캡처는 글자 인식이 몇 글자 틀릴 수 있으므로
    똑같은 자리가 없으면 가장 비슷한 한 곳을 exact=False로 돌려준다."""
    words, source = _words_from(base_dir, leaf, file_no, page_no)
    q = re.sub(r"\s+", "", query)
    if not q:
        return []
    joined, owner = "", []
    for i, w in enumerate(words):
        t = re.sub(r"\s+", "", w[0])
        joined += t
        owner += [i] * len(t)

    def hit(k, length, exact):
        used = [words[i] for i in sorted(set(owner[k:k + length]))]
        return {"box": [round(min(w[1] for w in used), 1), round(min(w[2] for w in used), 1),
                        round(max(w[3] for w in used), 1), round(max(w[4] for w in used), 1)],
                "text": joined[k:k + length], "exact": exact}

    hits, start = [], 0
    while True:
        k = joined.find(q, start)
        if k < 0:
            break
        hits.append(hit(k, len(q), True))
        start = k + len(q)
    if hits or source != "ocr" or len(q) < 6:
        return hits
    best = (0.0, 0, 0)
    for length in range(max(4, len(q) - 2), len(q) + 3):
        for k in range(0, len(joined) - length + 1):
            sm = difflib.SequenceMatcher(None, q, joined[k:k + length], autojunk=False)
            if sm.quick_ratio() >= 0.75:
                ratio = sm.ratio()
                if ratio > best[0]:
                    best = (ratio, k, length)
    return [hit(best[1], best[2], False)] if best[0] >= 0.75 else []


def find_text(base_dir, leaf, query, file_no=1, page_no=1):
    """문구가 있는 자리의 상자 목록(locate의 box만)."""
    return [h["box"] for h in locate(base_dir, leaf, query, file_no, page_no)]


def _frame_count(path):
    if not _has_pil():
        return 1
    with _pil().Image.open(path) as im:
        return getattr(im, "n_frames", 1)


def _plain_pdf_text(path, entry, page_no):
    """글자 위치를 찾는 도구가 없을 때 pypdf로 읽은 쪽의 글. 가리거나 자른 쪽, 글자 정보가 없는 쪽은 None."""
    if entry.get("mask") or entry.get("crop"):
        return None
    nums = _page_numbers(entry.get("pages"), len(_reader(path).pages), os.path.basename(path))
    try:
        text = _reader(path).pages[nums[page_no - 1] - 1].extract_text() or ""
    except Exception:  # noqa: BLE001
        return None
    text = " ".join(text.split())
    return text or None


def exhibit_text(base_dir, leaf):
    """증거 사본에 실린 글 전체(PDF의 글자 정보나 글자 인식 결과). 읽을 수 없으면 None.
    점검기가 본문의 금액·날짜를 증거와 맞춰 보는 데 쓴다."""
    parts = []
    try:
        for i in range(1, len(leaf.files) + 1):
            entry, path, kind = _source(base_dir, leaf, i)
            if kind == "image":
                count = _frame_count(path)
            else:
                count = len(_page_numbers(entry.get("pages"), len(_reader(path).pages), os.path.basename(path)))
            for page_no in range(1, count + 1):
                try:
                    parts.append(" ".join(w[0] for w in page_words(base_dir, leaf, i, page_no)))
                except MissingTool:
                    text = _plain_pdf_text(path, entry, page_no) if kind == "pdf" else None
                    if text is None:
                        return None
                    parts.append(text)
    except EvidenceError:
        return None
    return " ".join(parts)[:30000]


def text_lines(base_dir, leaf, file_no=1, page_no=1):
    """쪽의 글을 줄 단위로: [(상자, 글)]. 좌표를 눈대중하지 않고 고르는 데 쓴다."""
    lines, order = {}, []
    for w in page_words(base_dir, leaf, file_no, page_no):
        if w[5] not in lines:
            lines[w[5]] = []
            order.append(w[5])
        lines[w[5]].append(w)
    out = []
    for key in order:
        ws = lines[key]
        out.append(([round(min(w[1] for w in ws), 1), round(min(w[2] for w in ws), 1),
                     round(max(w[3] for w in ws), 1), round(max(w[4] for w in ws), 1)],
                    " ".join(w[0] for w in ws)))
    return out


_TURN = {}


def orientation(im, key=None):
    """누운 그림을 바로 세우려면 적어야 할 rotate 값(90·180·270). 바로 서 있으면 0, 알 수 없으면 None."""
    if key is not None and key in _TURN:
        return _TURN[key]
    exe = shutil.which("tesseract")
    result = None
    if exe:
        work = tempfile.mkdtemp(dir=_tmpdir())
        src = os.path.join(work, "p.png")
        small = im.convert("L")
        if max(small.size) > 1800:
            k = 1800 / max(small.size)
            small = small.resize((round(small.width * k), round(small.height * k)))
        small.save(src)
        try:
            res = subprocess.run([exe, src, "stdout", "--psm", "0"], capture_output=True, text=True, timeout=120)
            out = res.stdout + res.stderr
        except (OSError, subprocess.SubprocessError):
            out = ""
        shutil.rmtree(work, ignore_errors=True)
        turn = re.search(r"Rotate: (\d+)", out)
        sure = re.search(r"Orientation confidence: ([\d.]+)", out)
        if turn and sure:
            result = int(turn.group(1)) if float(sure.group(1)) >= 3.0 else 0
    if key is not None:
        _TURN[key] = result
    return result


def skew_angle(base_dir, leaf, file_no=1, page_no=1):
    """글줄이 기운 각도(도). 이 값을 straighten에 적으면 바로 선다. 잴 수 없으면 None."""
    im, _ = page_image(base_dir, leaf, file_no, page_no)
    w, h = im.size
    lines = {}
    for word in page_words(base_dir, leaf, file_no, page_no):
        lines.setdefault(word[5], []).append(((word[1] + word[3]) / 200 * w, (word[2] + word[4]) / 200 * h))
    slopes = []
    for pts in lines.values():
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        if len(pts) < 3 or max(xs) - min(xs) < 0.2 * w:
            continue
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        var = sum((x - mx) ** 2 for x in xs)
        slopes.append(sum((x - mx) * (y - my) for x, y in pts) / var)
    if len(slopes) < 2:
        return None
    slopes.sort()
    return round(math.degrees(math.atan(-slopes[len(slopes) // 2])), 1)


# ── 발췌 그림 ───────────────────────────────────────────────────────────
def grid_image(im):
    """10% 간격 눈금과 숫자를 얹은 그림(좌표를 읽는 용도)."""
    from PIL import ImageDraw
    g = im.convert("RGB").copy()
    d = ImageDraw.Draw(g, "RGBA")
    w, h = g.size
    try:
        f = _font(max(14, min(w, h) / 45))
    except EvidenceError:
        f = None
    for i in range(5, 100, 5):
        major = i % 10 == 0
        col = (220, 0, 0, 170) if major else (220, 0, 0, 70)
        x, y = round(w * i / 100), round(h * i / 100)
        d.line([(x, 0), (x, h)], fill=col, width=2 if major else 1)
        d.line([(0, y), (w, y)], fill=col, width=2 if major else 1)
        if major:
            for pos in ((x + 3, 2), (2, y + 2)):
                d.rectangle([pos[0] - 1, pos[1], pos[0] + (f.size * 1.3 if f else 16), pos[1] + (f.size * 1.2 if f else 12)],
                            fill=(255, 255, 255, 215))
                d.text(pos, str(i), fill=(200, 0, 0, 255), font=f)
    return g


def make_excerpt(base_dir, leaf, cfg, out_png):
    """증거의 한 부분을 잘라 붉은 상자로 표시한 그림을 만든다. 원본 글자는 덮지 않는다."""
    Image = _pil().Image
    from PIL import ImageDraw
    file_no, page_no = int(cfg.get("file") or 1), int(cfg.get("page") or 1)
    im, info = page_image(base_dir, leaf, file_no, page_no)
    w, h = im.size
    boxes = [list(_box(b, "boxes")) for b in cfg.get("boxes") or []]
    finds, notes = cfg.get("find") or [], []
    for q in [finds] if isinstance(finds, str) else finds:
        hits = locate(base_dir, leaf, q, file_no, page_no)
        if not hits:
            raise EvidenceError(f"{leaf.id}: 문구를 찾지 못했습니다: {q!r} — `evidence.py find`로 쪽의 글을 "
                                "줄 단위로 보고 문구를 고치거나 crop·boxes를 직접 적으십시오.")
        if not hits[0]["exact"]:
            notes.append(f"{leaf.no}: 「{q}」을(를) 글자 인식 결과의 비슷한 자리(「{hits[0]['text']}」)에서 찾았습니다. "
                         "그림을 열어 붉은 상자의 위치를 확인하십시오.")
        x0, y0, x1, y1 = hits[0]["box"]
        boxes.append([max(0, x0 - 0.7), max(0, y0 - 0.25), min(100, x1 + 0.7), min(100, y1 + 0.25)])
    crops = cfg.get("crops") or ([cfg["crop"]] if cfg.get("crop") else [])
    crops = [list(_box(c, "crop")) for c in crops]
    if not crops and boxes:                               # 표시한 곳의 위아래 몇 줄까지 저절로 잡는다
        tall = max(b[3] - b[1] for b in boxes)
        pad = max(4.0, 1.5 * tall)
        y0, y1 = max(0.0, min(b[1] for b in boxes) - pad), min(100.0, max(b[3] for b in boxes) + pad)
        try:
            lines = [box for box, _text in text_lines(base_dir, leaf, file_no, page_no)]
        except EvidenceError:
            lines = []
        for _lx0, ly0, _lx1, ly1 in lines:                # 줄을 반으로 가르지 않게 줄 경계에 맞춘다
            if ly0 < y0 < ly1:
                y0 = ly1 + 0.3 if (y0 - ly0) > (ly1 - ly0) / 2 else ly0 - 0.5
            if ly0 < y1 < ly1:
                y1 = ly0 - 0.3 if (ly1 - y1) > (ly1 - ly0) / 2 else ly1 + 0.5
        y0, y1 = max(0.0, y0), min(100.0, y1)
        inside = [ln for ln in lines if ln[1] >= y0 and ln[3] <= y1]
        if inside:                                         # 가로는 그 안에 든 글줄의 폭(책상 같은 배경은 뺀다)
            x0, x1 = min(ln[0] for ln in inside) - 2.5, max(ln[2] for ln in inside) + 2.5
        else:
            band = im.crop(_px((0, y0, 100, y1), im.size)).convert("L").point(lambda v: 255 if v < 235 else 0)
            ink = band.getbbox()
            x0, x1 = (ink[0] / w * 100 - 2, ink[2] / w * 100 + 2) if ink else (0.0, 100.0)
        x0, x1 = min([x0] + [b[0] - 1.5 for b in boxes]), max([x1] + [b[2] + 1.5 for b in boxes])
        crops = [[max(0.0, x0), y0, min(100.0, x1), y1]]
    if not crops:
        crops = [[0.0, 0.0, 100.0, 100.0]]
    marked = im.copy()
    draw = ImageDraw.Draw(marked)
    line = max(3, round(w / 330))                        # 200dpi A4에서 5px(약 0.6mm)
    for b in boxes:
        draw.rectangle(_px(b, im.size), outline=RED_BOX, width=line)
    pieces = [marked.crop(_px(c, im.size)) for c in crops]
    if len(pieces) == 1:
        out = pieces[0]
    else:                                                  # 떨어진 부분은 세로로 잇고 사이에 (중략)
        gap_h = max(40, round(h * 0.022))
        width = max(p.width for p in pieces)
        out = Image.new("RGB", (width, sum(p.height for p in pieces) + gap_h * (len(pieces) - 1)), "white")
        y = 0
        d = ImageDraw.Draw(out)
        try:
            f, gap_text = _font(gap_h * 0.55), "(중략)"
        except MissingTool:                                # 한글 글꼴이 없는 환경
            from PIL import ImageFont
            f, gap_text = ImageFont.load_default(), "( ... )"
        for i, p in enumerate(pieces):
            if i:
                d.rectangle([0, y, width, y + gap_h], fill=(236, 236, 236))
                tw = d.textlength(gap_text, font=f)
                d.text(((width - tw) / 2, y + gap_h * 0.18), gap_text, font=f, fill=(110, 110, 110))
                y += gap_h
            out.paste(p, (0, y))
            y += p.height
    natural_mm = out.width / info["dpi"] * 25.4 if info["dpi"] else None
    if out.width > 1800:
        out = out.resize((1800, round(out.height * 1800 / out.width)), Image.LANCZOS)
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    out.save(out_png, "PNG")
    return {"size": out.size, "boxes": boxes, "crops": crops, "kind": info["kind"],
            "natural_mm": natural_mm, "page_ratio": h / w, "notes": notes}


# ── 호증 사본 PDF ───────────────────────────────────────────────────────
def split_rows(im):
    """긴 캡처를 나눌 행 위치. 글자를 가로지르지 않도록 내용이 없는 행을 고른다."""
    w, h = im.size
    if h <= w * LONG_RATIO:
        return []
    n = math.ceil(h / (w * SLICE_RATIO))
    window = max(8, round(w * 0.1))
    cuts = []
    for i in range(1, n):
        target = round(h * i / n)
        top, bottom = max(1, target - window), min(h - 1, target + window)
        quiet = []
        for y in range(top, bottom):
            ext = im.crop((0, y, w, y + 1)).getextrema()
            if all(lo == hi for lo, hi in (ext if isinstance(ext[0], tuple) else (ext,))):
                quiet.append(y)
        if quiet:                                # 가장 가까운 빈 띠의 한가운데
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
        else:                                    # 빈 행이 없으면 변화가 가장 적은 행
            small = im.crop((0, top, w, bottom)).convert("L").resize((64, bottom - top))
            data = small.tobytes()
            spread = [max(data[r * 64:(r + 1) * 64]) - min(data[r * 64:(r + 1) * 64]) for r in range(bottom - top)]
            cuts.append(top + min(range(len(spread)), key=lambda r: (spread[r], abs(top + r - target))))
    return cuts


def _image_pages(im, dpi):
    """사진·캡처를 A4 쪽 그림으로 올린다. 가로로 긴 것은 가로 용지, 아주 긴 캡처는 여러 쪽."""
    Image = _pil().Image
    w, h = im.size
    notes = []
    pw, ph = (297.0, 210.0) if w > h * 1.15 else (210.0, 297.0)
    cw, ch = pw - 2 * PAGE_SIDE, ph - PAGE_TOP - PAGE_BOTTOM
    cuts = split_rows(im)
    if cuts:
        edges = [0] + cuts + [h]
        pieces = [im.crop((0, a, w, b)) for a, b in zip(edges, edges[1:])]
        scale = min(cw / w, ch / max(p.height for p in pieces))
        notes.append(f"긴 그림을 {len(pieces)}쪽으로 나눔")
    else:
        pieces = [im]
        scale = min(cw / w, ch / h, 25.4 / 100)            # 100dpi보다 크게 늘리지 않는다
    to_px = lambda mm: round(mm / 25.4 * dpi)              # noqa: E731
    pages = []
    for piece in pieces:
        size = (max(1, to_px(piece.width * scale)), max(1, to_px(piece.height * scale)))
        if size != piece.size:
            piece = piece.resize(size, Image.LANCZOS)
        canvas = Image.new("RGB", (to_px(pw), to_px(ph)), "white")
        canvas.paste(piece, ((canvas.width - piece.width) // 2, to_px(PAGE_TOP)))
        pages.append(canvas)
    return pages, notes


def _as_pdf_page(im, dpi, quality):
    buf = io.BytesIO()
    im.save(buf, "PDF", resolution=dpi, quality=quality)
    buf.seek(0)
    return _pypdf().PdfReader(buf).pages[0]


def _label_page(text):
    """호증 번호만 찍힌 작은 PDF 쪽과 그 크기(pt). 글자는 스킬에 든 벡터 도형이라 글꼴이 없어도 된다."""
    try:
        data, w, h = _pdfpage().label_pdf(text, LABEL_PT)
    except _pdfpage().Unsupported as e:
        raise EvidenceError(str(e))
    return _pypdf().PdfReader(io.BytesIO(data)).pages[0], w, h


def _put_label(page, text):
    """쪽의 오른쪽 위에 호증 번호를 찍는다. 그 자리가 비어 있는 쪽(사진·캡처를 올린 쪽)에 쓴다."""
    label, lw, lh = _label_page(text)
    box = page.mediabox
    left, bottom, w, h = float(box.left), float(box.bottom), float(box.width), float(box.height)
    page.merge_transformed_page(label, _pypdf().Transformation().translate(
        left + w - LABEL_RIGHT * MM - lw, bottom + h - LABEL_TOP * MM - lh))


def _corner_is_blank(im, label_w, label_h, page_w, page_h):
    """쪽 그림의 오른쪽 위(호증 번호를 찍을 자리)가 비어 있는지."""
    sx, sy = im.width / page_w, im.height / page_h
    pad = 1.5 * MM
    left = page_w - LABEL_RIGHT * MM - label_w - pad
    top = LABEL_TOP * MM - pad
    if left < 0 or top < 0:
        return False
    region = im.convert("L").crop((int(left * sx), int(top * sy), int((page_w - LABEL_RIGHT * MM + pad) * sx),
                                   int((LABEL_TOP * MM + label_h + pad) * sy)))
    lo, _hi = region.getextrema()
    return lo >= 238


def _stamp(writer, page, text, raster):
    """PDF 첫 쪽에 호증 번호를 찍어 writer에 넣는다. 오른쪽 위가 비어 있으면 그 자리에, 글자가
    있으면 쪽 전체를 조금(4%가량) 줄여 내리고 위에 생긴 띠에 찍는다."""
    pypdf = _pypdf()
    label, lw, lh = _label_page(text)
    box = page.cropbox
    left, bottom, w, h = float(box.left), float(box.bottom), float(box.width), float(box.height)
    if raster is not None and _corner_is_blank(raster, lw, lh, w, h):
        new = writer.add_page(page)
        new.merge_transformed_page(label, pypdf.Transformation().translate(
            left + w - LABEL_RIGHT * MM - lw, bottom + h - LABEL_TOP * MM - lh))
        return "오른쪽 위 여백에 번호 표시"
    band = BAND * MM
    s = (h - band) / h
    blank = pypdf.PageObject.create_blank_page(width=w, height=h)
    blank.merge_transformed_page(page, pypdf.Transformation().translate(-left, -bottom).scale(s, s)
                                 .translate(w * (1 - s) / 2, 0))
    new = writer.add_page(blank)
    new.merge_transformed_page(label, pypdf.Transformation().translate(
        w - LABEL_RIGHT * MM - lw, h - (band + lh) / 2))
    return "첫 쪽을 조금 줄여 위쪽 띠에 번호 표시"


def _plain_image(path, entry):
    """Pillow 없이 사진·캡처를 쪽에 올린 PDF(bytes)와 알림. 그림을 고쳐야 하는 편집이 적혀 있으면 하지 않는다."""
    name = os.path.basename(path)
    if entry.get("mask"):
        raise MissingTool(f"{name}: 가림(mask)은 그림 자체를 고쳐야 해서 Pillow가 있어야 합니다"
                          f"(검은 상자를 덮기만 하면 가린 내용이 파일 안에 남습니다). {NO_PIL}.")
    if entry.get("crop"):
        raise MissingTool(f"{name}: 자르기(crop)는 그림 자체를 고쳐야 해서 Pillow가 있어야 합니다"
                          f"(보이는 범위만 좁히면 잘라 낸 부분이 파일 안에 남습니다). {NO_PIL}.")
    rot = int(entry.get("rotate") or 0) % 360
    if rot not in (0, 90, 180, 270):
        raise EvidenceError(f"rotate는 90, 180, 270 중 하나입니다(시계 방향): {entry.get('rotate')!r}")
    tilt = float(entry.get("straighten") or 0)
    if abs(tilt) > 15:
        raise EvidenceError(f"straighten은 기울어진 사진을 바로 세우는 작은 각도(도)입니다: {entry.get('straighten')!r}")
    pp = _pdfpage()
    try:
        data, notes = pp.image_pages(path, rot, tilt, PAGE_SIDE, PAGE_TOP, PAGE_BOTTOM, LONG_RATIO, SLICE_RATIO)
    except pp.Unsupported as e:
        raise MissingTool(f"{e} {NO_PIL}.")
    if entry.get("enhance"):
        notes.append("밝기 고르기(enhance)는 하지 못함(Pillow 없음)")
    return data, notes


def _build_exhibit(base_dir, leaf, dpi, quality, label):
    """증거 하나의 파일들을 순서대로 이어 PDF 한 개로 만든다."""
    pypdf = _pypdf()
    writer = pypdf.PdfWriter()
    notes, warns, first = [], [], True
    for entry in leaf.files:
        path = _entry_path(base_dir, entry)
        name, kind = os.path.basename(path), _kind(path)
        if kind == "media":
            raise EvidenceError(f"{leaf.id}: 녹음·영상 파일({name})은 문서와 한 호증으로 묶지 않습니다. "
                                "증거를 따로 나누십시오.")
        if kind == "office":
            path, kind = _office_to_pdf(path), "pdf"
            notes.append(f"{name}: PDF로 바꿈")
        if entry.get("mask"):
            notes.append(f"{name}: 일부 가림({len(entry['mask'])}곳)")
        if entry.get("crop"):
            notes.append(f"{name}: 가장자리를 잘라 냄")
        if kind == "image" and not _has_pil():
            data, more = _plain_image(path, entry)
            notes += [f"{name}: {m}" for m in more]
            for page in pypdf.PdfReader(io.BytesIO(data)).pages:
                new = writer.add_page(page)
                if first and label:
                    _put_label(new, leaf.no)
                first = False
            continue
        if kind == "image":
            src = _pil().Image.open(path)
            for n in range(getattr(src, "n_frames", 1)):
                src.seek(n)
                edited = _edit_image(src, entry)
                if not entry.get("rotate"):
                    turn = orientation(edited, (path, os.path.getmtime(path), n,
                                                json.dumps(entry, sort_keys=True, ensure_ascii=False)))
                    if turn:
                        warns.append(f'{leaf.no} {name}: 누운 사진으로 보입니다. 직접 열어 보고, 누워 있으면 '
                                     f'이 파일에 "rotate": {turn}을 적으십시오.')
                pages, more = _image_pages(edited, dpi)
                notes += [f"{name}: {m}" for m in more]
                for canvas in pages:
                    new = writer.add_page(_as_pdf_page(canvas, dpi, quality))
                    if first and label:
                        _put_label(new, leaf.no)
                    first = False
            continue
        reader = _reader(path)
        total = len(reader.pages)
        nums = _page_numbers(entry.get("pages"), total, name)
        if len(set(nums)) < total and entry.get("pages"):
            notes.append(f"{name}: {total}쪽 가운데 {entry['pages']}쪽만 넣음(일부)")
        redraw = bool(entry.get("mask") or entry.get("crop") or entry.get("enhance") or entry.get("straighten"))
        if redraw and not _has_pil():
            raise MissingTool(f"{name}: 가림·자르기·바로 세우기·밝기 고르기를 한 PDF 쪽은 그림으로 바꿔 고쳐야 해서 "
                              f"Pillow가 있어야 합니다. {NO_PIL}.")
        rot = int(entry.get("rotate") or 0) % 360
        for no in nums:
            raster = None
            if redraw:                    # 가리거나 자른 쪽은 그림으로 바꿔 밑의 글자 정보까지 없앤다
                img = _edit_image(_raster(path, no, 200), entry)
                page = _as_pdf_page(img, 200, quality)
                raster = img
            else:
                holder = pypdf.PdfWriter()
                page = holder.add_page(reader.pages[no - 1])
                if rot:
                    page.rotate(rot)
                if page.rotation:
                    page.transfer_rotation_to_content()
            if first and label:
                if raster is None:
                    try:
                        raster = _raster(path, no, 72)
                        if rot:
                            raster = raster.rotate(-rot, expand=True)
                    except (EvidenceError, OSError, subprocess.SubprocessError):
                        raster = None
                _stamp(writer, page, leaf.no, raster)
            else:
                writer.add_page(page)
            first = False
    writer.add_metadata({"/Title": f"{leaf.no} {leaf.title}"})
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue(), len(writer.pages), list(dict.fromkeys(notes)), list(dict.fromkeys(warns))


def fingerprint(base_dir, leaf):
    """증거 하나의 편집 설정과 원본 파일 상태. 묶음을 만든 뒤 달라졌는지 볼 때 쓴다."""
    files = []
    for entry in leaf.files:
        full = find_file(base_dir, str(entry.get("path") or ""))
        stat = [os.path.getsize(full), int(os.path.getmtime(full))] if full else None
        files.append([entry, stat])
    label = leaf.item.get("label", leaf.group.item.get("label", True)) is not False
    return json.dumps({"files": files, "label": label}, sort_keys=True, ensure_ascii=False)


def _remove_previous(out_dir):
    """앞서 이 도구가 만든 파일만 지운다(증거목록에 적힌 것)."""
    path = os.path.join(out_dir, MANIFEST)
    if not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return
    for row in old.get("exhibits", []):
        name = row.get("file")
        if name and os.path.basename(name) == name and os.path.isfile(os.path.join(out_dir, name)):
            os.remove(os.path.join(out_dir, name))
    os.remove(path)


def bundle(spec, out_dir, zip_path=None, max_mb=LIMIT_FILE_MB):
    """호증 사본을 만들어 out_dir에 넣고 증거목록(JSON)을 쓴다. 돌려주는 값은 증거목록."""
    base = spec.get("_base_dir", ".")
    ex = resolve(spec)
    stage = tempfile.mkdtemp(dir=_tmpdir())     # 다 만든 뒤에 옮긴다. 도중에 실패하면 앞서 만든 묶음은 그대로 남는다
    rows, warnings, plain_images = [], [], False
    for lf in ex.leaves:
        row = {"no": lf.no, "title": lf.title, "id": lf.id, "file": None, "pages": 0, "bytes": 0,
               "sources": [str(f.get("path")) for f in lf.files], "notes": []}
        for key in ("date", "author", "proves", "captured_by", "captured_at", "recorded_by",
                    "recorded_at", "speakers", "memo"):
            if lf.item.get(key):
                row[key] = lf.item[key]
        rows.append(row)
        if not lf.files:
            row["notes"].append("받은 파일 없음 — 준비해서 직접 내야 함")
            continue
        paths = [_entry_path(base, f) for f in lf.files]
        if all(_kind(p) == "media" for p in paths):
            if len(paths) > 1:
                raise EvidenceError(f"{lf.id}: 녹음·영상 파일은 하나씩 따로 증거로 적으십시오.")
            ext = os.path.splitext(paths[0])[1].lower()
            row["file"] = file_stem(lf.no, lf.title) + ext
            row["state"] = fingerprint(base, lf)
            shutil.copyfile(paths[0], os.path.join(stage, row["file"]))
            row["bytes"] = os.path.getsize(paths[0])
            row["notes"].append("녹음·영상: 녹음된 사람, 녹음한 사람, 일시와 장소를 밝혀야 함. 법원이 명하거나 "
                                "상대방이 요구하면 녹취서 제출(민사소송규칙 제121조)")
            if ext not in MEDIA_OK:
                row["notes"].append(f"{ext[1:].upper()}은 전자소송이 받는 형식이 아님 — MP3·M4A·MP4 등으로 바꿔야 함")
            if row["bytes"] > LIMIT_MEDIA_MB * 1048576:
                warnings.append(f"{lf.no}: 용량 {row['bytes'] / 1048576:.1f}MB — 멀티미디어 파일 한도 {LIMIT_MEDIA_MB}MB 초과")
            continue
        label = lf.item.get("label", lf.group.item.get("label", True)) is not False
        # Pillow가 없으면 사진을 원본 그대로 넣으므로 해상도를 낮춰 다시 만들어도 같다
        attempts = ((200, 85), (150, 80), (120, 72)) if _has_pil() else ((200, 85),)
        try:
            for dpi, quality in attempts:
                data, pages, notes, warns = _build_exhibit(base, lf, dpi, quality, label)
                if len(data) <= max_mb * 1048576:
                    break
        except MissingTool as e:               # 이 환경에서 못 하는 일: 이 증거만 건너뛰고 이유를 남긴다
            row.update(state=fingerprint(base, lf), skipped=str(e))
            row["notes"].append(f"이 환경에서 사본을 만들지 못함 — {e}")
            warnings.append(f"{lf.no} {lf.title}: 사본을 만들지 못했습니다 — {e}")
            continue
        if not _has_pil() and any(_kind(p) == "image" for p in paths):
            plain_images = True
        warnings += warns
        if dpi != 200:
            notes.append(f"용량을 줄이려고 사진 해상도를 {dpi}dpi로 낮춤")
        if len(data) > max_mb * 1048576:
            warnings.append(f"{lf.no}: 용량 {len(data) / 1048576:.1f}MB — 파일 1개 한도 {max_mb:g}MB 초과. "
                            "가지번호로 나누거나 쪽수를 줄여야 함"
                            + ("(Pillow가 있는 환경에서 만들면 사진 해상도를 낮춰 줄인다)" if not _has_pil() else ""))
        if not label:
            notes.append("호증 번호를 찍지 않음")
        row.update(file=file_stem(lf.no, lf.title) + ".pdf", pages=pages, bytes=len(data),
                   notes=row["notes"] + notes, state=fingerprint(base, lf), text=exhibit_text(base, lf))
        with open(os.path.join(stage, row["file"]), "wb") as f:
            f.write(data)
    total = sum(r["bytes"] for r in rows)
    if total > LIMIT_TOTAL_MB * 1048576:
        warnings.append(f"전체 용량 {total / 1048576:.1f}MB — 문서 1건에 붙이는 파일 합계 {LIMIT_TOTAL_MB}MB 초과. 나누어 제출")
    missing = [f"{r['no']} {r['title']}" for r in rows if not r["file"] and not r.get("skipped")]
    if missing:
        warnings.append("파일이 없는 증거: " + ", ".join(missing))
    if plain_images:
        warnings.append("Pillow가 없어 사진·캡처를 다시 압축하지 않고 원본 그대로 넣었습니다. 누운 사진을 "
                        "알아보는 일도 하지 않았으니 사본을 열어 방향을 확인하십시오.")
    unused = [f"{lf.no} {lf.title}" for lf in ex.leaves if lf not in ex.cited] if not ex.fixed else []
    if unused:
        warnings.append("본문에서 인용하지 않은 증거: " + ", ".join(unused))
    manifest = {"created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "exhibits": rows,
                "total_bytes": total, "warnings": warnings}
    os.makedirs(out_dir, exist_ok=True)
    _remove_previous(out_dir)
    for r in rows:
        if r["file"]:
            shutil.move(os.path.join(stage, r["file"]), os.path.join(out_dir, r["file"]))
    with open(os.path.join(out_dir, MANIFEST), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    if zip_path:
        os.makedirs(os.path.dirname(os.path.abspath(zip_path)), exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for r in rows:                       # 증거 파일만 넣는다(목록·메모는 넣지 않음)
                if r["file"]:
                    z.write(os.path.join(out_dir, r["file"]), r["file"])
    return manifest


# ── 명령 ────────────────────────────────────────────────────────────────
def load_spec(path):
    with open(path, encoding="utf-8") as f:
        spec = json.load(f)
    spec["_base_dir"] = os.path.dirname(os.path.abspath(path))
    return spec


def _size(n):
    return f"{n / 1048576:.1f}MB" if n >= 1048576 else f"{max(1, round(n / 1024))}KB"


def cmd_number(args):
    spec = load_spec(args.spec)
    ex = resolve(spec)
    how = "명세에 적힌 번호" if ex.fixed else (
        "목록 순서" if (spec.get("meta") or {}).get("evidence_order") == "listed" else "본문에 처음 인용된 순서")
    print(f"호증 번호 ({how})")
    for lf in ex.leaves:
        files = f"파일 {len(lf.files)}개" if lf.files else "파일 없음"
        cited = "" if ex.fixed or lf in ex.cited else "  ※ 본문 인용 없음"
        print(f"  {lf.no}\t{lf.title}\t[[{lf.id}]]\t{files}{cited}")
    if not ex.leaves:
        print("  (evidence가 비어 있습니다)")


def cmd_bundle(args):
    spec = load_spec(args.spec)
    m = bundle(spec, args.out, zip_path=args.zip, max_mb=args.max_mb)
    print(f"증거 묶음: {args.out}")
    for r in m["exhibits"]:
        if r["file"]:
            pages = f"{r['pages']}쪽, " if r["pages"] else ""
            print(f"  {r['no']}\t{r['title']}\t{r['file']} ({pages}{_size(r['bytes'])})")
        else:
            print(f"  {r['no']}\t{r['title']}\t" + ("(사본 못 만듦)" if r.get("skipped") else "(파일 없음)"))
        for n in r["notes"]:
            print(f"      - {n}")
    print(f"합계 {_size(m['total_bytes'])} — 전자소송 기준: 파일 1개 {LIMIT_FILE_MB}MB, 문서 1건에 붙이는 파일 합계 {LIMIT_TOTAL_MB}MB")
    for w in m["warnings"]:
        print(f"[주의] {w}")
    if args.zip:
        print(f"ZIP: {args.zip} (증거 파일만 들어 있음)")
    print(f"증거목록: {os.path.join(args.out, MANIFEST)}")


def cmd_table(args):
    """증거목록을 사용자에게 줄 표(마크다운)로 찍는다."""
    path = args.dir if args.dir.endswith(".json") else os.path.join(args.dir, MANIFEST)
    with open(path, encoding="utf-8") as f:
        made = json.load(f)
    print("| 호증 | 제목 | 작성일 | 증명할 사실 | 쪽수 | 상태 | 비고 |")
    print("|---|---|---|---|---|---|---|")
    for r in made.get("exhibits", []):
        state = "사본 있음" if r.get("file") else ("사본 못 만듦" if r.get("skipped") else "직접 준비")
        notes = [n for n in r.get("notes", []) if "받은 파일 없음" not in n]
        if r.get("memo"):
            notes.append(str(r["memo"]))
        cells = [r["no"], r["title"], r.get("date", ""), r.get("proves", ""), str(r.get("pages") or ""),
                 state, " / ".join(notes)]
        print("| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in cells) + " |")


def _leaf_arg(args):
    spec = load_spec(args.spec)
    return spec["_base_dir"], resolve(spec).leaf(args.id)


def _say_skew(base, lf, file_no, page_no):
    try:
        entry, _path, kind = _source(base, lf, file_no)
        if kind == "image" and not entry.get("rotate"):
            turn = orientation(page_image(base, lf, file_no, page_no)[0])
            if turn:
                print(f'누운 그림으로 보입니다. 이 파일에 "rotate": {turn}을 적으면 바로 섭니다(적은 뒤에는 좌표를 다시 읽을 것).')
                return
        angle = skew_angle(base, lf, file_no, page_no)
    except EvidenceError:
        return
    if angle is not None and abs(angle) >= 0.4:
        print(f'글줄이 {abs(angle)}도 기울어 있습니다. 이 파일에 "straighten": {angle}을 적으면 바로 섭니다'
              "(적은 뒤에는 좌표를 다시 읽을 것).")


def cmd_grid(args):
    base, lf = _leaf_arg(args)
    im, _ = page_image(base, lf, args.file, args.page, raw=args.raw)
    g = grid_image(im)
    if max(g.size) > 2000:
        k = 2000 / max(g.size)
        g = g.resize((round(g.width * k), round(g.height * k)))
    g.save(args.out)
    which = "돌리기만 한 원본 쪽(crop·mask 좌표용)" if args.raw else "편집을 마친 쪽(excerpt 좌표용)"
    print(f"눈금 그림: {args.out} — {lf.no} {lf.title}, {which}. 눈금은 10% 간격, 좌표는 [왼쪽, 위, 오른쪽, 아래] %")
    _say_skew(base, lf, args.file, args.page)


def cmd_find(args):
    base, lf = _leaf_arg(args)
    if args.text:
        hits = locate(base, lf, args.text, args.file, args.page)
        if not hits:
            print("찾지 못했습니다. 문구 없이 실행하면 이 쪽의 글을 줄 단위로 보여 줍니다.")
            sys.exit(1)
        for h in hits:
            print(json.dumps(h["box"]))
            if not h["exact"]:
                print(f"  ※ 글자가 똑같지는 않습니다. 글자 인식 결과 「{h['text']}」의 자리입니다. 그림에서 위치를 확인하십시오.")
    else:
        for box, text in text_lines(base, lf, args.file, args.page):
            print(f"{json.dumps(box)}\t{text}")
        _say_skew(base, lf, args.file, args.page)


def _boxes(values, what):
    out = []
    for v in values or []:
        try:
            out.append([float(x) for x in v.split(",")])
        except ValueError:
            raise EvidenceError(f"{what}는 「왼쪽,위,오른쪽,아래」 네 숫자입니다: {v!r}")
    return out


def cmd_cut(args):
    base, lf = _leaf_arg(args)
    cfg = {"file": args.file, "page": args.page, "boxes": _boxes(args.box, "--box"), "find": args.find or []}
    crops = _boxes(args.crop, "--crop")
    if crops:
        cfg["crops"] = crops
    info = make_excerpt(base, lf, cfg, args.out)
    print(f"발췌 그림: {args.out} ({info['size'][0]}×{info['size'][1]}px) — {lf.no} {lf.title}")
    print("  crop:", json.dumps([[round(v, 1) for v in c] for c in info["crops"]]),
          " boxes:", json.dumps([[round(v, 1) for v in b] for b in info["boxes"]]))


def cmd_doctor(_args):
    def has(mod):
        try:
            __import__(mod)
            return True
        except ImportError:
            return False
    try:
        pdf_ok = bool(_pypdf().__version__)
    except EvidenceError:
        pdf_ok = False
    pil = _has_pil()
    raster = shutil.which("pdftoppm") or ("PyMuPDF" if has("fitz") else "") or ("pypdfium2" if has("pypdfium2") else "")
    text = shutil.which("pdftotext") or ("PyMuPDF" if has("fitz") else "") or ("pdfplumber" if has("pdfplumber") else "")
    tess = shutil.which("tesseract")
    kor = bool(tess) and "kor" in subprocess.run([tess, "--list-langs"], capture_output=True, text=True).stdout.split()
    try:
        font = _font_file()[0]
    except EvidenceError:
        font = ""
    print(f"파이썬 {sys.version.split()[0]}")
    print("설치 없이 되는 일(스킬에 든 pypdf·호증 번호 글자):"
          + ("" if pdf_ok else " — pypdf를 불러오지 못해 안 됨(파이썬 3.9 이상 필요)"))
    print("  JPG·PNG 사진과 캡처, PDF를 호증 사본으로 묶고 번호 찍기 / 돌리기·바로 세우기 / 긴 캡처 나누기 /"
          " 소장 DOCX 만들기·점검·계산")
    rows = [
        ("Pillow — 가림·자르기·밝기 고르기, 발췌 그림, PDF 쪽 고치기, GIF·BMP·TIFF·WEBP 그림", pil,
         "없으면 그 증거·그림만 건너뛰고 이유를 알린다"),
        ("PDF 쪽을 그림으로(발췌·가림)", bool(raster), "poppler, PyMuPDF나 pypdfium2"),
        ("PDF 글자 위치 찾기(find)", bool(text), "poppler나 pdfplumber — 없으면 grid로 좌표를 읽는다"),
        ("그림 글자 찾기(OCR, 없어도 됨)", kor, "tesseract와 한국어 데이터 — 없으면 grid로 좌표를 읽는다"),
        ("문서 파일을 PDF로(DOCX·TXT 등)", bool(shutil.which("soffice") or shutil.which("libreoffice")),
         "LibreOffice — 없으면 PDF로 저장한 파일을 받는다"),
        ("한글 글꼴(발췌 그림의 「(중략)」, 없어도 됨)", bool(font), "없으면 「( ... )」로 표시"),
        ("아이폰 사진 HEIC(없어도 됨)", has("pillow_heif"), "pillow-heif — 없으면 JPG로 받는다"),
    ]
    print("있으면 더 되는 일:")
    for name, ok, fix in rows:
        print(f"  [{'있음' if ok else '없음'}] {name}" + ("" if ok else f" → {fix}"))


def main():
    ap = argparse.ArgumentParser(description="증거 정리 도구")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("number", help="호증 번호표")
    a.add_argument("spec")
    a.set_defaults(fn=cmd_number)
    a = sub.add_parser("bundle", help="호증 사본 PDF 묶음과 증거목록")
    a.add_argument("spec")
    a.add_argument("-o", "--out", required=True, help="증거 파일을 둘 폴더")
    a.add_argument("--zip", help="증거 파일만 담은 zip 경로")
    a.add_argument("--max-mb", type=float, default=LIMIT_FILE_MB, help="파일 1개 용량 한도(MB)")
    a.set_defaults(fn=cmd_bundle)
    for name, fn, helptext in (("grid", cmd_grid, "눈금을 얹은 쪽 그림"), ("find", cmd_find, "글자 위치 찾기"),
                               ("cut", cmd_cut, "발췌 그림 만들기")):
        a = sub.add_parser(name, help=helptext)
        a.add_argument("spec")
        a.add_argument("id", help="증거 id")
        if name == "find":
            a.add_argument("text", nargs="?", help="찾을 문구(빼면 쪽의 글을 줄 단위로 보여 준다)")
        a.add_argument("--file", type=int, default=1, help="증거의 몇 번째 파일인지(1부터)")
        a.add_argument("--page", type=int, default=1, help="그 파일의 몇 번째 쪽인지(1부터)")
        if name != "find":
            a.add_argument("-o", "--out", required=True)
        if name == "grid":
            a.add_argument("--raw", action="store_true", help="자르기·가림 전의 쪽(crop·mask 좌표를 정할 때)")
        if name == "cut":
            a.add_argument("--crop", action="append", help="자를 범위 「왼쪽,위,오른쪽,아래」(쪽 기준 %%). 여러 번 쓰면 (중략)으로 잇는다")
            a.add_argument("--box", action="append", help="붉은 상자 「왼쪽,위,오른쪽,아래」(쪽 기준 %%)")
            a.add_argument("--find", action="append", help="붉은 상자를 칠 문구")
        a.set_defaults(fn=fn)
    a = sub.add_parser("table", help="증거목록을 사용자에게 줄 표로")
    a.add_argument("dir", help="증거 묶음 폴더(또는 증거목록.json)")
    a.set_defaults(fn=cmd_table)
    a = sub.add_parser("doctor", help="이 환경에서 되는 일")
    a.set_defaults(fn=cmd_doctor)
    args = ap.parse_args()
    try:
        args.fn(args)
    except BrokenPipeError:                 # 출력을 head 같은 명령으로 잘라 본 경우
        os._exit(0)
    except EvidenceError as e:
        print(f"증거 오류: {e}", file=sys.stderr)
        sys.exit(2)
    except (OSError, json.JSONDecodeError) as e:
        print(f"읽지 못했습니다: {e!r}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
