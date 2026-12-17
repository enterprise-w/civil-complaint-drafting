#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""소장 점검기 (표준 라이브러리만 사용).

  python3 check_complaint.py --spec spec.json --docx 소장.docx [--pdf 소장.pdf] [--evidence 증거]
  python3 check_complaint.py --docx 손으로_고친_소장.docx --mode self --final

명세(JSON)와 DOCX를 각각 점검한다. Word에서 손으로 고친 DOCX만 따로 점검해도 된다.
--evidence에 증거 묶음 폴더(evidence.py bundle이 만든 것)를 주면 번호·제목·파일을 명세와 맞춰 본다.
  [오류]  제출 전에 반드시 고칠 것(하나라도 있으면 종료 코드 1)
  [주의]  사람이 보고 판단할 것
  [확인]  통과한 항목
형식과 대조만 본다. 주장이 맞는지, 증거가 사실을 뒷받침하는지는 사람이 판단한다.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from xml.etree import ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evidence as evtool  # noqa: E402

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NBSP = " "
PLACEHOLDER_RE = re.compile(r"【[^】]*】?|】|○○+|◯◯+|OOO|XXX|\?\?\?|TODO|미확인|확인 ?필요|20  \.")
EXH_RE = re.compile(r"(갑|을)\s?제\s?(\d+)\s?호증(?:의\s?(\d+))?")
MONEY_RE = re.compile(r"\d{1,3}(?:,\d{3})+원|\d+원")
AGENT_RE = re.compile(r"변호사|법무사|법률사무소|법무법인|소송대리인|법무사사무소")
TOOL_RE = re.compile(r"claude|anthropic|chatgpt|openai|gemini|gpt", re.I)
RRN_RE = re.compile(r"(?<!\d)\d{6}\s?-\s?[1-8]\d{6}(?!\d)")
BANNER = "※ 검토본입니다"
PAGE = {"w": 11906, "h": 16838, "top": 2551, "bottom": 1701, "left": 1134, "right": 1134}
MM = 56.693


class Report:
    def __init__(self):
        self.err, self.warn, self.ok = [], [], []

    def e(self, msg):
        self.err.append(msg)

    def w(self, msg):
        self.warn.append(msg)

    def o(self, msg):
        self.ok.append(msg)

    def show(self):
        for tag, items in (("오류", self.err), ("주의", self.warn), ("확인", self.ok)):
            for m in items:
                print(f"[{tag}] {m}")
        print(f"\n결과: 오류 {len(self.err)}건, 주의 {len(self.warn)}건, 확인 {len(self.ok)}건")
        return 1 if self.err else 0


def norm(s):
    return s.replace(NBSP, " ")


def texts(node, skip=("path", "_base_dir", "font", "mode", "stage", "filing", "evidence_order",
                       "files", "find", "of", "id", "label", "part")):
    if isinstance(node, str):
        yield norm(node)
    elif isinstance(node, dict):
        for k, v in node.items():
            if k not in skip:
                yield from texts(v)
    elif isinstance(node, list):
        for v in node:
            yield from texts(v)


def exhibit_key(m):
    return (m.group(1), int(m.group(2)), int(m.group(3)) if m.group(3) else 0)


# 본문 인용은 묶어 쓰는 꼴도 받는다: 「갑 제4호증의 1, 2」「갑 제1, 2호증」「갑 제1 내지 3호증」「갑 제1호증, 제2호증」
_NUMS = r"((?:\s?[,·]\s?\d{1,3}(?![\d.]))*)(?:\s?(?:내지|~|∼)\s?(\d{1,3}))?"
CITE_RE = re.compile(r"(?:(갑|을)\s?)?제\s?(\d+)" + _NUMS + r"\s?호증(?:의\s?(\d+)" + _NUMS + r")?")


def _expand(first, more, upto):
    nums = [int(first)] + [int(x) for x in re.findall(r"\d+", more or "")]
    if upto:
        nums += list(range(nums[-1] + 1, int(upto) + 1))
    return nums


def cite_keys(text):
    keys, side = [], None
    for m in CITE_RE.finditer(norm(text)):
        side = m.group(1) or side
        if not side:
            continue
        mains = _expand(m.group(2), m.group(3), m.group(4))
        if m.group(5):
            keys += [(side, n, 0) for n in mains[:-1]]
            keys += [(side, mains[-1], sub) for sub in _expand(m.group(5), m.group(6), m.group(7))]
        else:
            keys += [(side, n, 0) for n in mains]
    return keys


def exhibit_name(k):
    return f"{k[0]} 제{k[1]}호증" + (f"의 {k[2]}" if k[2] else "")


def check_exhibits(cited, listed, rep):
    """본문에 인용한 호증과 입증방법 목록을 맞춰 본다."""
    whole = set()
    for k in cited:        # 가지번호 없이 「갑 제4호증」이라고 인용하면 그 가지번호 전부를 인용한 것으로 본다
        subs = {x for x in listed if x[:2] == k[:2]}
        whole |= subs if (k[2] == 0 and k not in listed and subs) else {k}
    cited = sorted(whole)
    if not listed:
        rep.w("입증방법 목록이 비어 있습니다.")
    dup = sorted({k for k in listed if listed.count(k) > 1})
    for k in dup:
        rep.e(f"입증방법 목록에 두 번 나오는 호증: {exhibit_name(k)}")
    for k in sorted(set(cited) - set(listed)):
        rep.e(f"본문에 인용했지만 입증방법 목록에 없는 호증: {exhibit_name(k)}")
    for k in sorted(set(listed) - set(cited)):
        rep.w(f"입증방법 목록에 있지만 본문에서 인용하지 않은 호증: {exhibit_name(k)}")
    for side in ("갑", "을"):
        mains = sorted({k[1] for k in listed if k[0] == side})
        if mains and mains != list(range(1, len(mains) + 1)):
            rep.e(f"{side}호증 번호가 1부터 이어지지 않습니다: {mains}")
        for n in mains:
            subs = sorted(k[2] for k in set(listed) if k[0] == side and k[1] == n)
            if subs != [0] and subs != list(range(1, len(subs) + 1)):
                rep.e(f"{side} 제{n}호증의 가지번호가 1부터 이어지지 않습니다: {subs}")
    if listed and not dup and not (set(cited) - set(listed)):
        rep.o(f"호증 대조: 목록 {len(set(listed))}건, 본문 인용 {len(set(cited))}건")


def check_style(body_text, rep):
    bad_dates = re.findall(r"\d{4}-\d{1,2}-\d{1,2}|\d{4}년\s?\d{1,2}월\s?\d{1,2}일|\d{4}\.\d{1,2}\.\d{1,2}\.?", body_text)
    if bad_dates:
        rep.w("날짜 표기를 '2026. 3. 10.' 꼴로 맞추십시오: " + ", ".join(sorted(set(bad_dates))[:5]))
    plain = re.findall(r"(?<![\d,])\d{5,}원", body_text)
    if plain:
        rep.w("금액에 천 단위 쉼표가 없습니다: " + ", ".join(sorted(set(plain))[:5]))
    if RRN_RE.search(body_text):
        rep.w("주민등록번호로 보이는 숫자가 있습니다. 문서에 꼭 필요한지 확인하십시오.")


SENT_END = re.compile(r"습니다(?:\([^()]*\))?\.")
PAST = re.compile(r"(였|았|었|했|됐|렸|겼|졌|웠|셨)습니다(?:\([^()]*\))?\.$")
NEGATIVE = re.compile(r"(않았|못하였|못했|없었|아니었)습니다(?:\([^()]*\))?\.$")
DATE = re.compile(r"\d{4}\. \d{1,2}\. \d{1,2}\.")


def uncited_facts(body):
    """날짜가 있는 과거형 사실을 적었는데 호증 인용이 하나도 없는 문단. 하지 않았다는 문장만 있는
    문단, 조문을 든 문단(법리 설명), 산식을 적은 문단(계산)은 뺀다. 인용은 문단 안 어디에 있어도 된다."""
    found = []
    for b in body or []:
        chunks = [b["p"]] if isinstance(b.get("p"), str) else [x for x in b.get("list") or [] if isinstance(x, str)]
        for chunk in chunks:
            text, start = norm(re.sub(r"【[^】]*】", "", chunk)), 0
            if EXH_RE.search(text) or re.search(r"제\d+조", text) or re.search(r"[×÷]", text):
                continue
            for m in SENT_END.finditer(text):
                sent, start = text[start:m.end()].strip(), m.end()
                if DATE.search(sent) and PAST.search(sent) and not NEGATIVE.search(sent):
                    found.append(sent)
                    break
    return found


def amounts_in(text):
    """글에 나오는 금액 값들. 「1,200만 원」「3억 2,000만」 같은 꼴도 숫자로 바꾼다."""
    t = re.sub(r"\s+", "", text)
    vals = set()
    for m in re.finditer(r"(\d[\d,]*)억(?:(\d[\d,]*)만)?", t):
        vals.add(int(m.group(1).replace(",", "")) * 100000000 + int((m.group(2) or "0").replace(",", "")) * 10000)
    for m in re.finditer(r"(\d[\d,]*)만", t):
        vals.add(int(m.group(1).replace(",", "")) * 10000)
    for m in re.finditer(r"\d[\d,]{3,}", t):
        digits = m.group(0).replace(",", "")
        if digits:
            vals.add(int(digits))
    return vals


def dates_in(text):
    """글에 나오는 날짜: (연, 월, 일)의 집합과 연도 없이 적힌 (월, 일)의 집합."""
    t = re.sub(r"\s+", "", text)
    full, short = set(), set()
    for m in re.finditer(r"(\d{4})[.\-/년](\d{1,2})[.\-/월](\d{1,2})", t):
        full.add((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in re.finditer(r"(?<!\d)(\d{2})\.(\d{1,2})\.(\d{1,2})(?!\d)", t):
        full.add((2000 + int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in re.finditer(r"(\d{1,2})월(\d{1,2})일", t):
        short.add((int(m.group(1)), int(m.group(2))))
    return full, short


def check_figures(body, rows, rep):
    """증거를 인용한 문장의 금액(1만 원 이상)과 날짜가 그 증거의 글에 나오는지 본다. 증거의 글은
    글자 정보나 글자 인식으로 읽은 것이라 틀릴 수 있으므로 못 찾은 것은 [주의]로만 알린다."""
    texts_of = {}
    for r in rows:
        m = EXH_RE.fullmatch(norm(str(r.get("no", ""))))
        if m:
            texts_of[exhibit_key(m)] = r.get("text")
    found, missing = 0, []
    for b in body or []:
        chunks = [b["p"]] if isinstance(b.get("p"), str) else [x for x in b.get("list") or [] if isinstance(x, str)]
        for chunk in chunks:
            text, start = norm(re.sub(r"【[^】]*】", "", chunk)), 0
            for m in SENT_END.finditer(text):
                sent, start = text[start:m.end()], m.end()
                keys = []
                for k in cite_keys(sent):
                    keys += [k] if k in texts_of else [x for x in texts_of if x[:2] == k[:2]]
                if not keys or any(texts_of[k] is None for k in keys):
                    continue
                source = " ".join(texts_of[k] for k in keys)
                values, (full, short) = amounts_in(source), dates_in(source)
                where = exhibit_name(keys[0]) + (" 등" if len(set(keys)) > 1 else "")
                plain = re.sub(r"\([^()]*호증[^()]*\)", "", sent)
                for amt in MONEY_RE.findall(plain):
                    value = int(re.sub(r"\D", "", amt))
                    if value >= 10000:
                        if value in values:
                            found += 1
                        else:
                            missing.append(f"{amt}({where})")
                for y, mo, d in re.findall(r"(\d{4})\. (\d{1,2})\. (\d{1,2})\.", plain):
                    if (int(y), int(mo), int(d)) in full or (int(mo), int(d)) in short:
                        found += 1
                    else:
                        missing.append(f"{y}. {mo}. {d}.({where})")
    missing = list(dict.fromkeys(missing))
    if missing:
        rep.w(f"인용한 증거에서 찾지 못한 금액·날짜 {len(missing)}건: " + " / ".join(missing[:6])
              + " — 증거 원본을 열어 본문과 맞는지 확인(글자 인식이 틀렸거나 다른 증거에 적힌 것일 수 있음)")
    elif found:
        rep.o(f"본문의 금액·날짜 {found}건을 인용한 증거에서 찾음")


def check_bundle(ex, base_dir, out_dir, rep, body=None):
    """증거 묶음(evidence.py bundle)이 지금 명세와 맞는지 본다."""
    path = os.path.join(out_dir, evtool.MANIFEST)
    if not os.path.isfile(path):
        rep.e(f"증거 묶음 폴더에 {evtool.MANIFEST}이 없습니다. evidence.py bundle로 다시 만드십시오: {out_dir}")
        return
    with open(path, encoding="utf-8") as f:
        made = json.load(f)
    rows = made.get("exhibits", [])
    want = [(lf.no, lf.title, evtool.fingerprint(base_dir, lf) if lf.files else None) for lf in ex.leaves]
    have = [(r.get("no"), r.get("title"), r.get("state")) for r in rows]
    if want != have:
        if [w[:2] for w in want] != [h[:2] for h in have]:
            why = "번호나 제목이 바뀜"
        else:
            why = "원본 파일이나 편집 설정이 바뀜: " + ", ".join(w[0] for w, h in zip(want, have) if w != h)
        rep.e(f"증거 묶음이 지금 명세와 다릅니다({why}). evidence.py bundle로 다시 만드십시오.")
        return
    bad, total, files = False, 0, 0
    for r in rows:
        if not r.get("file"):
            continue
        full = os.path.join(out_dir, r["file"])
        if not os.path.isfile(full) or os.path.getsize(full) == 0:
            rep.e(f"증거 묶음에 파일이 없습니다: {r['file']}")
            bad = True
            continue
        size = os.path.getsize(full)
        total += size
        files += 1
        if r["file"].lower().endswith(".pdf"):
            with open(full, "rb") as f:
                if f.read(5) != b"%PDF-":
                    rep.e(f"PDF가 아닙니다: {r['file']}")
                    bad = True
            if size > evtool.LIMIT_FILE_MB * 1048576:
                rep.w(f"{r['file']}: {size / 1048576:.1f}MB — 전자소송 파일 1개 한도 {evtool.LIMIT_FILE_MB}MB 초과")
        elif size > evtool.LIMIT_MEDIA_MB * 1048576:
            rep.w(f"{r['file']}: {size / 1048576:.1f}MB — 멀티미디어 파일 한도 {evtool.LIMIT_MEDIA_MB}MB 초과")
    listed = {r["file"] for r in rows if r.get("file")} | {evtool.MANIFEST}
    extra = sorted(n for n in os.listdir(out_dir) if n not in listed and not n.startswith("."))
    if extra:
        rep.w("증거 묶음 폴더에 목록에 없는 파일이 있습니다(제출 전에 치울 것): " + ", ".join(extra[:5]))
    if total > evtool.LIMIT_TOTAL_MB * 1048576:
        rep.w(f"증거 파일 합계 {total / 1048576:.1f}MB — 문서 1건에 붙이는 파일 합계 {evtool.LIMIT_TOTAL_MB}MB 초과. 나누어 제출")
    for r in rows:
        if r.get("skipped"):
            rep.w(f"{r['no']} {r['title']}: 이 환경에서 사본을 만들지 못했습니다 — {r['skipped']} "
                  "그 도구가 있는 환경에서 다시 묶거나 사용자가 직접 준비할 것")
            continue
        for n in r.get("notes") or []:
            if "일부" in n or "가림" in n:
                rep.w(f"{r['no']} {n} — 일부만 내거나 가린 사실을 제출할 때 밝힐 것")
    if not bad:
        rep.o(f"증거 묶음: 호증 {len(rows)}건 가운데 파일 {files}건, 합계 {total / 1048576:.1f}MB, 번호·제목이 명세와 일치")
        check_figures(body, rows, rep)


def check_spec(spec, rep, final):
    try:                                   # [[id]] 인용을 호증 번호로 바꿔 놓고 본다
        resolved, ex = evtool.apply(spec)
    except evtool.EvidenceError as e:
        rep.e(f"증거: {e}")
        return None, None
    raw_body = norm(" ".join(texts(spec.get("body", []))) + " " + " ".join(texts(spec.get("appendices", []))))
    base_dir = spec.get("_base_dir", ".")
    spec = resolved
    meta = spec.get("meta", {})
    mode = meta.get("mode", "self")
    parties = spec.get("parties") or {}
    pl, df = parties.get("plaintiffs") or [], parties.get("defendants") or []
    if not pl or not df:
        rep.e("원고와 피고가 각각 1명 이상 있어야 합니다.")
    for who, people in (("원고", pl), ("피고", df)):
        for p in people:
            if not p.get("name"):
                rep.e(f"{who}의 이름이 없습니다.")
            if not p.get("lines"):
                rep.e(f"{who} {p.get('name', '')}의 주소가 없습니다(송달에 필요).")
    if pl and mode == "self":
        contact = " ".join(" ".join(p.get("lines", [])) for p in pl)
        if not re.search(r"\d{2,4}-\d{3,4}-\d{4}|@", contact):
            rep.w("원고 연락처(전화번호나 전자우편)가 없습니다(민사소송규칙 제2조 제1항 제2호).")
    if mode == "attorney" and not parties.get("attorney"):
        rep.e("소송대리인 명의인데 parties.attorney가 없습니다.")
    court = meta.get("court", "")
    if not court:
        rep.e("법원(meta.court)이 비어 있습니다.") if final else rep.w("법원(meta.court)이 아직 비어 있습니다.")
    elif not re.search(r"(법원|지원)$", re.sub(r"【[^】]*】", "", court).strip()):
        rep.w(f"법원 이름을 확인하십시오: {court}")
    date = meta.get("date", "")
    if not date:
        rep.e("작성일(meta.date)이 비어 있습니다.") if final else rep.w("작성일(meta.date)이 아직 비어 있습니다.")
    elif not re.fullmatch(r"\d{4}\. \d{1,2}\. \d{1,2}\.", norm(date)):
        rep.w(f"작성일 표기를 '2026. 3. 10.' 꼴로 맞추십시오: {date}")

    claims = [c if isinstance(c, str) else " ".join([c.get("text", "")] + c.get("sub", []))
              for c in spec.get("claims") or []]
    claim_text = norm(" ".join(claims))
    body_text = norm(" ".join(texts(spec.get("body", []))) + " " + " ".join(texts(spec.get("appendices", []))))
    if not claims:
        rep.e("청구취지가 비어 있습니다.")
    else:
        if not any("소송비용" in c for c in claims):
            rep.w("청구취지에 소송비용 부담 항목이 없습니다.")
        money_claim = bool(re.search(r"원[을를]?\s?지급하라|돈을 지급하라", claim_text))
        if money_claim and not any("가집행" in c for c in claims):
            rep.w("금전 지급 청구인데 가집행 선고 항목이 없습니다.")
        if "소장 부본 송달" in claim_text and "연 12%" not in claim_text:
            rep.w("소장 부본 송달 다음 날부터의 이율이 연 12%가 아닙니다. "
                  "소송촉진 등에 관한 특례법 제3조 제1항의 현행 법정이율을 확인하십시오.")
        if money_claim and "다 갚는 날까지" not in claim_text:
            rep.w("지연손해금 종기('다 갚는 날까지')가 청구취지에 없습니다. 원금만 청구하는지 확인하십시오.")
        first = norm(claims[0])
        for amt in sorted(set(MONEY_RE.findall(first))):
            if amt not in body_text:
                rep.e(f"청구취지 금액이 청구원인·별지에 나오지 않습니다(산정 근거 누락 또는 불일치): {amt}")
        dates = set(re.findall(r"\d{4}\. \d{1,2}\. \d{1,2}\.", first))
        for d in sorted(dates):
            if d not in body_text:
                rep.e(f"청구취지의 기산일이 청구원인에 나오지 않습니다: {d}")
        if MONEY_RE.search(first) and not [a for a in set(MONEY_RE.findall(first)) if a not in body_text]:
            rep.o("청구취지 금액이 청구원인·별지에 모두 나옵니다.")

    cited = cite_keys(body_text)
    listed = []
    for ev in spec.get("evidence") or []:
        m = EXH_RE.fullmatch(norm(ev.get("no", "")).strip())
        if not m:
            rep.e(f"호증 번호 표기를 '갑 제1호증' 또는 '갑 제1호증의 1' 꼴로 맞추십시오: {ev.get('no')!r}")
        else:
            listed.append(exhibit_key(m))
        if not ev.get("title"):
            rep.e(f"{ev.get('no')}의 표목(증거 이름)이 없습니다.")
    check_exhibits(cited, listed, rep)

    # 증거 파일과 인용 방식
    if not ex.fixed and evtool.ALIAS_RE.search(raw_body):
        typed = sorted({m.group(0) for m in EXH_RE.finditer(evtool.ALIAS_RE.sub("", raw_body))})
        if typed:
            rep.w("본문에 호증 번호를 직접 적은 곳이 있습니다(자동으로 매긴 번호와 어긋날 수 있음). "
                  "[[id]]로 바꾸십시오: " + ", ".join(typed[:5]))
    with_files = [lf for lf in ex.leaves if lf.files]
    for lf in with_files:
        for entry in lf.files:
            p = str(entry.get("path") or "")
            if not evtool.find_file(base_dir, p):
                rep.e(f"{lf.no} {lf.title}: 증거 파일이 없습니다: {p}")
    if ex.leaves and not with_files:
        rep.w("증거 파일을 하나도 받지 않고 쓴 소장입니다. 날짜·금액·이름을 원본과 대조해 달라고 알리십시오.")
    elif len(with_files) < len(ex.leaves):
        rep.w("받은 파일이 없는 증거(사용자가 직접 준비해 내야 함): "
              + ", ".join(f"{lf.no} {lf.title}" for lf in ex.leaves if not lf.files))
    gaps = uncited_facts(spec.get("body"))
    if gaps:
        rep.w(f"증거 인용이 없는 사실 문단 {len(gaps)}곳: " + " / ".join(f"'{g[:40]}…'" for g in gaps[:4])
              + " — 증거를 빠뜨렸는지, 다툼이 없을 사실인지 확인")

    whole = " ".join(texts({k: v for k, v in spec.items() if k != "evidence"})
                     ) + " " + " ".join(str(e.get("title", "")) for e in spec.get("evidence") or [])
    left = PLACEHOLDER_RE.findall(whole)
    if left:
        if final:
            rep.e(f"제출본인데 명세에 확인 표시·빈칸 {len(left)}건: "
                  + " / ".join(dict.fromkeys(x[:40] for x in left)))
    else:
        rep.o("명세에 확인 표시(【 】)와 빈칸 없음")

    if mode == "self":
        front = " ".join(texts([parties, spec.get("signature", []), meta.get("author", ""),
                                spec.get("attachments", [])]))
        hit = sorted(set(AGENT_RE.findall(front)))
        if hit:
            rep.e("본인 명의 소장의 당사자 표시·서명·첨부서류에 대리인 표시가 있습니다: " + ", ".join(hit))
        hit = sorted(set(AGENT_RE.findall(body_text)))
        if hit:
            rep.w("청구원인에 다음 낱말이 있습니다. 사실관계 서술이면 두고, 작성자 표시이면 지우십시오: "
                  + ", ".join(hit))
    plain_end = re.findall(r"[가-힣]+(?<!니)다\.(?=\s|$)", " ".join(      # 따옴표로 옮긴 남의 말은 빼고 본다
        re.sub(r"\"[^\"]*\"|“[^”]*”|「[^」]*」", "", norm(b["p"])) for b in spec.get("body", [])
        if isinstance(b.get("p"), str)))
    if plain_end:
        rep.w("청구원인에 '합니다'체가 아닌 문장 끝이 있습니다: " + ", ".join(sorted(set(plain_end))[:5]))
    if not any("h1" in b for b in spec.get("body", [])):
        rep.w("청구원인에 번호 제목(h1)이 없습니다. 쟁점별로 나누면 읽기 쉽습니다.")
    check_style(body_text + " " + claim_text, rep)
    return ex, spec.get("body")


# ── DOCX ────────────────────────────────────────────────────────────────
def style_maps(z):
    sizes, lines, based, default_p = {}, {}, {}, None
    dsz, dline = 20, (240, "auto")
    if "word/styles.xml" in z.namelist():
        root = ET.fromstring(z.read("word/styles.xml"))
        sz = root.find(f"{W}docDefaults/{W}rPrDefault/{W}rPr/{W}sz")
        if sz is not None:
            dsz = int(sz.get(f"{W}val"))
        sp = root.find(f"{W}docDefaults/{W}pPrDefault/{W}pPr/{W}spacing")
        if sp is not None and sp.get(f"{W}line"):
            dline = (int(sp.get(f"{W}line")), sp.get(f"{W}lineRule") or "auto")
        for st in root.findall(f"{W}style"):
            sid = st.get(f"{W}styleId")
            b = st.find(f"{W}basedOn")
            if b is not None:
                based[sid] = b.get(f"{W}val")
            sz = st.find(f"{W}rPr/{W}sz")
            if sz is not None:
                sizes[sid] = int(sz.get(f"{W}val"))
            sp = st.find(f"{W}pPr/{W}spacing")
            if sp is not None and sp.get(f"{W}line"):
                lines[sid] = (int(sp.get(f"{W}line")), sp.get(f"{W}lineRule") or "auto")
            if st.get(f"{W}type") == "paragraph" and st.get(f"{W}default") == "1":
                default_p = sid

    def resolve(table, sid):
        seen = set()
        while sid and sid not in seen:
            if sid in table:
                return table[sid]
            seen.add(sid)
            sid = based.get(sid)
        return None
    return dsz, dline, default_p, (lambda s: resolve(sizes, s)), (lambda s: resolve(lines, s))


def para_text(p):
    out = []
    for el in p.iter():
        if el.tag == f"{W}t":
            out.append(el.text or "")
        elif el.tag == f"{W}tab":
            out.append("\t")
    return norm("".join(out))


def scan_part(root, maps, small, tight, red):
    dsz, dline, default_p, size_of, line_of = maps
    for p in root.iter(f"{W}p"):
        ps = p.find(f"{W}pPr/{W}pStyle")
        pstyle = ps.get(f"{W}val") if ps is not None else default_p
        has_text, banner = False, para_text(p).strip().startswith(BANNER)
        for r in p.iter(f"{W}r"):
            t = "".join(x.text or "" for x in r.findall(f"{W}t"))
            if not t.strip():
                continue
            has_text = True
            sz = r.find(f"{W}rPr/{W}sz")
            if sz is not None:
                size = int(sz.get(f"{W}val"))
            else:
                rs = r.find(f"{W}rPr/{W}rStyle")
                size = (size_of(rs.get(f"{W}val")) if rs is not None else None) or size_of(pstyle) or dsz
            if size < 24:
                small.append((size / 2, norm(t).strip()[:30]))
            col = r.find(f"{W}rPr/{W}color")
            if (not banner and col is not None
                    and (col.get(f"{W}val") or "").upper() in ("DC0000", "FF0000", "C00000")):
                red.append(norm(t).strip()[:30])
        if has_text and p.find(f".//{W}drawing") is None:
            sp = p.find(f"{W}pPr/{W}spacing")
            if sp is not None and sp.get(f"{W}line"):
                line, rule = int(sp.get(f"{W}line")), sp.get(f"{W}lineRule") or "auto"
            else:
                line, rule = line_of(pstyle) or dline
            if (rule == "auto" and line < 360) or (rule != "auto" and line < 480):
                shown = f"{line / 240:g}줄" if rule == "auto" else f"고정 {line / 20:g}pt"
                tight.append((shown, para_text(p).strip()[:30]))


def check_docx(path, rep, mode, final, with_spec=False):
    try:
        z = zipfile.ZipFile(path)
        doc = ET.fromstring(z.read("word/document.xml"))
    except Exception as ex:  # noqa: BLE001
        rep.e(f"DOCX를 열지 못했습니다: {ex}")
        return
    names = z.namelist()
    maps = style_maps(z)

    # 쪽 설정 (민사소송규칙 제4조 제2항 제1호)
    sects = list(doc.iter(f"{W}sectPr"))
    if not sects:
        rep.e("쪽 설정(sectPr)이 없습니다.")
    for s in sects:
        sz, mar = s.find(f"{W}pgSz"), s.find(f"{W}pgMar")
        if sz is None or mar is None:
            rep.e("용지 크기나 여백 설정이 없습니다.")
            continue
        w, h = int(sz.get(f"{W}w")), int(sz.get(f"{W}h"))
        if abs(w - PAGE["w"]) > 30 or abs(h - PAGE["h"]) > 30:
            rep.e(f"용지가 A4 세로가 아닙니다: {w / MM:.0f}mm × {h / MM:.0f}mm")
        for key, label in (("top", "위"), ("left", "왼쪽"), ("right", "오른쪽"), ("bottom", "아래")):
            v = abs(int(mar.get(f"{W}{key}")))
            if v < PAGE[key] - 30:
                rep.e(f"{label} 여백이 {v / MM:.1f}mm로 기준({PAGE[key] / MM:.0f}mm)보다 좁습니다.")
            elif v > PAGE[key] + 60:
                rep.w(f"{label} 여백이 {v / MM:.1f}mm로 기준({PAGE[key] / MM:.0f}mm)과 다릅니다.")
    if sects and not [m for m in rep.err if "여백" in m or "용지" in m]:
        rep.o("용지 A4 세로, 여백 위 45mm·좌우 20mm·아래 30mm")

    # 글자 크기·줄간격 (같은 항 제2호) — 쪽 번호가 있는 꼬리말은 제외
    small, tight, red = [], [], []
    scan_part(doc, maps, small, tight, red)
    for extra in ("word/footnotes.xml", "word/endnotes.xml"):
        if extra in names:
            scan_part(ET.fromstring(z.read(extra)), maps, small, tight, red)
    if small:
        rep.e(f"12pt보다 작은 글자 {len(small)}곳: " + " / ".join(f"{s:g}pt '{t}'" for s, t in small[:5]))
    else:
        rep.o("모든 본문 글자 12pt 이상")
    if tight:
        rep.e(f"줄간격이 1.5줄보다 좁은 문단 {len(tight)}곳: " + " / ".join(f"{s} '{t}'" for s, t in tight[:5]))
    else:
        rep.o("모든 문단 줄간격 1.5줄 이상")

    paras = [para_text(p) for p in doc.iter(f"{W}p")]
    has_banner = any(t.strip().startswith(BANNER) for t in paras)
    body = "\n".join(t for t in paras if not t.strip().startswith(BANNER))
    if has_banner and final:
        rep.e("검토본 안내문(※ 검토본입니다 …)이 남아 있습니다. 제출본으로 다시 만드십시오.")
    footers = ""
    for n in names:
        if re.fullmatch(r"word/(footer|header)\d*\.xml", n):
            xml = z.read(n).decode("utf-8", "replace")
            footers += " " + norm(" ".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml)))
            if "PAGE" in xml:
                footers += " [쪽번호]"
    if "[쪽번호]" not in footers:
        rep.w("쪽 번호가 없습니다.")

    # 남은 수정 흔적
    marks = []
    if doc.find(f".//{W}ins") is not None or doc.find(f".//{W}del") is not None:
        marks.append("변경 내용 추적")
    if any(n.startswith("word/comments") for n in names):
        marks.append("메모")
    if doc.find(f".//{W}vanish") is not None:
        marks.append("숨김 글자")
    if doc.find(f".//{W}highlight") is not None:
        marks.append("형광펜")
    if marks:
        msg = "문서에 남아 있는 것: " + ", ".join(marks)
        rep.e(msg + " — 제출본에서는 모두 지웁니다.") if final else rep.w(msg)
    left = list(dict.fromkeys([x[:30] for x in PLACEHOLDER_RE.findall(body)] + red))
    if left:
        msg = f"문서에 확인 표시·붉은 글씨 {len(left)}건: " + " / ".join(left)[:300]
        rep.e("제출본인데 " + msg) if final else rep.w(msg + " (제출 전에 모두 해결)")
    elif final:
        rep.o("문서에 확인 표시·붉은 글씨 없음")

    # 필수 구성
    flat = re.sub(r"\s+", "", body)
    for must in ("청구취지", "청구원인", "입증방법", "귀중"):
        if must not in flat:
            rep.e(f"문서에 없는 항목: {must}")
    if "첨부서류" not in flat:
        rep.w("'첨부서류'가 문서에 없습니다.")
    if not re.search(r"\d{4}\. \d{1,2}\. \d{1,2}\.", body.split("입증방법")[-1] if "입증방법" in body else body):
        (rep.e if final else rep.w)("작성일이 서명란에 없습니다.")

    # 호증 대조(문서만으로): 입증방법 제목 앞은 본문, 뒤는 목록
    lines = body.split("\n")
    squeezed = [re.sub(r"\s+", "", ln) for ln in lines]
    start = next((i for i, t in enumerate(squeezed) if t in ("입증방법", "증거방법", "입증자료")), None)
    if start is not None and not with_spec:
        end = next((i for i in range(start + 1, len(lines)) if squeezed[i].startswith("첨부서류")), len(lines))
        cited = cite_keys("\n".join(lines[:start]))
        # 목록 줄은 "갑 제1호증  차용증" 꼴이지만 앞에 "1." 같은 번호가 붙은 문서도 받는다.
        listed = [exhibit_key(x) for ln in lines[start + 1:end]
                  for x in [EXH_RE.search(ln[:30])] if x]
        check_exhibits(cited, listed, rep)

    # 작성자 흔적
    props = {}
    for n in ("docProps/core.xml", "docProps/app.xml"):
        if n in names:
            xml = z.read(n).decode("utf-8", "replace")
            for tag in ("dc:creator", "cp:lastModifiedBy", "Company", "Manager"):
                mm = re.search(rf"<{tag}[^>]*>([^<]*)</{tag}>", xml)
                if mm and mm.group(1).strip():
                    props[tag.split(":")[-1]] = mm.group(1).strip()
    if props:
        rep.o("문서 속성: " + ", ".join(f"{k}={v}" for k, v in props.items()))
    prop_text = " ".join(props.values())
    if TOOL_RE.search(prop_text):
        rep.e("문서 속성에 작성 도구 이름이 남아 있습니다: " + prop_text)
    if mode == "self":
        for where, text in (("문서 속성", prop_text), ("머리말·꼬리말", footers)):
            hit = sorted(set(AGENT_RE.findall(text)))
            if hit:
                rep.e(f"본인 명의 소장의 {where}에 대리인·작성자 표시가 있습니다: " + ", ".join(hit))
        hit = sorted(set(AGENT_RE.findall(body)))
        if hit:
            rep.w("본문에 다음 낱말이 있습니다. 사실관계 서술이면 두고, 작성자 표시이면 지우십시오: "
                  + ", ".join(hit))
        else:
            rep.o("본문·속성·꼬리말에 대리인·작성자 표시 없음")
    check_style(body, rep)


def check_pdf(path, rep):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as ex:
        rep.w(f"PDF를 열지 못했습니다: {ex}")
        return
    pages = len(re.findall(rb"/Type\s*/Page(?![s\w])", data))
    rep.o(f"PDF {pages}쪽, {len(data) / 1048576:.1f}MB")
    exe = shutil.which("pdftotext")
    if exe:                                # LibreOffice 미리보기에서만 생기는 줄 갈림을 세어 알려 준다
        try:
            text = subprocess.run([exe, path, "-"], capture_output=True, text=True, timeout=120).stdout
        except (OSError, subprocess.SubprocessError):
            text = ""
        cut = re.findall(r"\d\n(?:원(?!고)|호증|[조항](?=[\s.,)의에은는을를과와]|$))", text)
        if cut:
            rep.o(f"미리보기 PDF에서 숫자와 한글 사이에 줄이 갈린 곳 {len(cut)}곳(「12,000,000 / 원」 꼴). "
                  "LibreOffice로 만든 미리보기에서만 생기고 Word에서는 생기지 않으므로 문장을 고치지 않는다")
    for tag in (rb"/Author", rb"/Creator", rb"/Producer"):
        m = re.search(tag + rb"\s*\(([^)]*)\)", data)
        if m and (AGENT_RE.search(m.group(1).decode("latin-1", "replace"))
                  or TOOL_RE.search(m.group(1).decode("latin-1", "replace"))):
            rep.w(f"PDF 속성 {tag.decode()}에 작성자·도구 이름이 있습니다: {m.group(1)[:60]!r}")


def main():
    ap = argparse.ArgumentParser(description="소장 점검기")
    ap.add_argument("--spec", help="소장 명세 JSON")
    ap.add_argument("--docx", help="점검할 DOCX")
    ap.add_argument("--pdf", help="점검할 PDF(쪽수·속성)")
    ap.add_argument("--evidence", help="증거 묶음 폴더(evidence.py bundle이 만든 것)")
    ap.add_argument("--mode", choices=["self", "attorney"], help="명의(명세가 없을 때 지정)")
    ap.add_argument("--final", action="store_true", help="제출본 기준으로 점검")
    args = ap.parse_args()
    if not (args.spec or args.docx):
        ap.error("--spec 이나 --docx 중 하나는 있어야 합니다.")
    rep, mode, final = Report(), args.mode or "self", args.final
    if args.spec:
        with open(args.spec, encoding="utf-8") as f:
            spec = json.load(f)
        spec["_base_dir"] = os.path.dirname(os.path.abspath(args.spec))
        meta = spec.get("meta", {})
        mode = args.mode or meta.get("mode", "self")
        final = args.final or meta.get("stage") == "final"
        print(f"── 명세 점검 ({'제출본' if final else '검토본'}, {'본인 명의' if mode == 'self' else '소송대리인 명의'})")
        ex, body = check_spec(spec, rep, final)
        if args.evidence and ex is not None:
            check_bundle(ex, spec["_base_dir"], args.evidence, rep, body)
    elif args.evidence:
        ap.error("--evidence는 --spec과 함께 씁니다.")
    if args.docx:
        check_docx(args.docx, rep, mode, final, with_spec=bool(args.spec))
    if args.pdf:
        check_pdf(args.pdf, rep)
    sys.exit(rep.show())


if __name__ == "__main__":
    main()
