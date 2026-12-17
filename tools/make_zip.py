"""릴리스에 올릴 스킬 zip을 만든다.

    python3 tools/make_zip.py              # dist/civil-complaint-drafting.zip
    python3 tools/make_zip.py <스킬 폴더> <출력.zip>

- zip 안에서는 <스킬 폴더 이름>/... 아래에 둔다(claude.ai·Gemini는 맨 위 폴더에 SKILL.md가 있어야 받는다)
- 이름은 조합형(NFC)으로 바꾸고 UTF-8 표시를 붙인다
- .DS_Store, __pycache__는 넣지 않는다. 순서와 시각을 고정해 같은 내용이면 같은 zip이 나온다
"""
import os
import sys
import unicodedata
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if len(sys.argv) == 3:
    src, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
else:
    src = os.path.join(ROOT, "skills", "civil-complaint-drafting")
    out = os.path.join(ROOT, "dist", "civil-complaint-drafting.zip")
os.makedirs(os.path.dirname(out), exist_ok=True)
top = unicodedata.normalize("NFC", os.path.basename(src))
items = []
for d, dirs, files in os.walk(src):
    dirs[:] = sorted(x for x in dirs if x != "__pycache__")
    for f in files:
        if f == ".DS_Store" or f.endswith(".pyc"):
            continue
        full = os.path.join(d, f)
        rel = os.path.relpath(full, src).replace(os.sep, "/")
        items.append((unicodedata.normalize("NFC", top + "/" + rel), full))
items.sort()
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for arc, full in items:
        info = zipfile.ZipInfo(arc, date_time=(2026, 12, 17, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = (0o644 & 0xFFFF) << 16
        with open(full, "rb") as fh:
            z.writestr(info, fh.read())
print(out, len(items), "files", os.path.getsize(out), "bytes")

# Antigravity는 SKILL.md 본문(머리말 뒤)을 앞 24,000바이트까지만 읽는다.
with open(os.path.join(src, "SKILL.md"), encoding="utf-8") as fh:
    text = fh.read()
body = text[text.index("\n---", 4) + 4:] if text.startswith("---") else text
size = len(body.encode("utf-8"))
if size > 24000:
    print(f"경고: SKILL.md 본문 {size}바이트 — 24,000바이트를 넘어 Antigravity에서 끝부분이 잘린다", file=sys.stderr)
else:
    print(f"SKILL.md 본문 {size}바이트 (한도 24,000)")
