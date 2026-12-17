#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""소장 금액 계산기 (표준 라이브러리만 사용). 계산 과정을 함께 출력한다.

  python3 calc.py stamp 17500000
      인지액(종이·전자)과 사건 구분
  python3 calc.py interest 10000000 5 2025-07-01 2025-12-31
      원금 × 연이율 × 일수/365 (시작일·끝일 모두 포함)
  python3 calc.py ledger 10000000 5 2025-01-10 --pay 2025-11-20:2000000
      일부 변제가 있을 때의 충당(이자·지연손해금 → 원금 순)과 남은 원금

인수 순서는 두 명령 모두 「원금 이율 시작일」이다.
이율이 달라지는 날이 있으면 --rate-from 날짜:이율 을 덧붙인다(변제기 다음 날부터 지연이율이
다른 경우). 이율이 같은 구간은 나눠 적어도 이어서 한 번에 계산한다.

근거(2026. 12. 조문 확인): 인지액 — 민사소송 등 인지법 제2조·제7조·제16조 /
충당 순서 — 민법 제479조. 이율과 금액 기준은 바뀔 수 있으므로 쓸 때마다 현행 조문을 확인한다.
"""
import argparse
import datetime
import json
import sys
from fractions import Fraction

DAY = datetime.timedelta(days=1)


def won(n):
    return f"{int(n):,}원"


def parse_date(s):
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        sys.exit(f"날짜는 2025-03-10 꼴로 적습니다: {s}")


def kdate(d):
    return f"{d.year}. {d.month}. {d.day}."


# ── 인지액 ──────────────────────────────────────────────────────────────
def stamp_fee(amount):
    """민사소송 등 인지법 제2조 제1항·제2항."""
    if amount < 10_000_000:
        fee, rule = amount * 50 // 10000, "소가 × 0.50%"
    elif amount < 100_000_000:
        fee, rule = amount * 45 // 10000 + 5_000, "소가 × 0.45% + 5,000원"
    elif amount < 1_000_000_000:
        fee, rule = amount * 40 // 10000 + 55_000, "소가 × 0.40% + 55,000원"
    else:
        fee, rule = amount * 35 // 10000 + 555_000, "소가 × 0.35% + 555,000원"
    fee = 1_000 if fee < 1_000 else fee // 100 * 100
    return fee, rule


def e_filing(fee):
    """전자소송은 9/10(같은 법 제16조). 끝자리 처리 규정은 확인하지 못해 두 값을 함께 보인다."""
    exact = fee * 9 // 10
    floored = exact // 100 * 100
    return won(exact) if exact == floored else f"{won(exact)} (100원 미만을 버리면 {won(floored)})"


def cmd_stamp(args):
    a = args.amount
    fee, rule = stamp_fee(a)
    if a <= 30_000_000:
        kind = "소액사건 범위(3,000만 원 이하) — 금전·대체물·유가증권 지급 청구일 때(소액사건심판규칙 제1조의2)"
    elif a <= 500_000_000:
        kind = "단독판사 사건 범위(5억 원 이하)"
    else:
        kind = "합의부 사건 범위(5억 원 초과) — 예외는 민사 및 가사소송의 사물관할에 관한 규칙 제2조 단서"
    if args.json:
        print(json.dumps({"소송목적의 값": a, "소장 인지액": fee, "산식": rule,
                          "전자소송 인지액(9/10)": fee * 9 // 10, "사건 구분": kind},
                         ensure_ascii=False, indent=2))
        return
    print(f"소송목적의 값   {won(a)}  (이자·지연손해금 같은 부대청구는 넣지 않음 — 민사소송법 제27조 제2항)")
    print(f"소장 인지액     {won(fee)}  ({rule}, 100원 미만 버림 — 민사소송 등 인지법 제2조)")
    print(f"  전자소송      {e_filing(fee)}  (위 금액의 9/10 — 같은 법 제16조 제1항)")
    print(f"사건 구분       {kind}")
    print("전자 제출 금액의 끝자리 처리는 조문에 없어 확인하지 못했다. 실제 납부액은 납부 화면에 나오는 금액을 따른다.")
    print("송달료는 당사자 수와 사건 종류로 정해지고 금액이 바뀌므로 전자소송 포털이나 법원 안내로 확인한다.")


# ── 이자 ────────────────────────────────────────────────────────────────
def accrue(principal, rate, start, end):
    """[start, end] 양 끝 날을 포함한 일수로 일할 계산(1년 = 365일)."""
    days = (end - start).days + 1
    if days <= 0:
        return 0, Fraction(0)
    return days, Fraction(principal) * Fraction(str(rate)) / 100 * days / 365


def cmd_interest(args):
    start, end = parse_date(args.start), parse_date(args.end)
    days, amt = accrue(args.principal, args.rate, start, end)
    if days <= 0:
        sys.exit("끝일이 시작일보다 앞섭니다.")
    if args.json:
        print(json.dumps({"원금": args.principal, "연이율(%)": args.rate, "시작일": str(start),
                          "끝일": str(end), "일수": days, "금액(원 미만 버림)": int(amt)},
                         ensure_ascii=False, indent=2))
        return
    print(f"기간   {kdate(start)}부터 {kdate(end)}까지 {days}일(양 끝 날 포함)")
    print(f"계산   {won(args.principal)} × 연 {args.rate:g}% × {days}/365 = {float(amt):,.2f}원")
    print(f"금액   {won(int(amt))} (원 미만 버림)")
    print("판결 주문의 '…부터 …까지'처럼 양 끝 날을 모두 넣어 센다. 다른 방식(연 단위로 끊고 남은 일수만 일할, "
          "윤년 366일)을 쓰면 원 단위가 달라질 수 있으므로 서면에는 기간·일수·산식을 함께 적는다.")


# ── 변제충당 ────────────────────────────────────────────────────────────
def rate_segments(rates, start, end):
    """[start, end]를 구간으로 나눈다. rates = [(적용 시작일, 이율)] 오름차순."""
    segs, cur = [], start
    while cur <= end:
        rate = [r for d, r in rates if d <= cur][-1]
        later = [d for d, _ in rates if d > cur]
        stop = min(end, later[0] - DAY) if later else end
        if segs and segs[-1][2] == rate:          # 이율이 같은 구간은 이어서 한 번에 계산한다
            segs[-1] = (segs[-1][0], stop, rate)
        else:
            segs.append((cur, stop, rate))
        cur = stop + DAY
    return segs


def cmd_ledger(args):
    start = parse_date(args.start)
    rates = [(start, args.rate)]
    for item in args.rate_from or []:
        try:
            d, r = item.split(":")
            d, r = parse_date(d), float(r)
        except ValueError:
            sys.exit(f"--rate-from 은 2025-09-11:5 꼴로 적습니다: {item}")
        if d <= start:
            sys.exit(f"--rate-from 날짜({d})는 시작일({start})보다 뒤여야 합니다. 처음 이율은 둘째 인수로 줍니다.")
        rates.append((d, r))
    rates.sort()
    pays = []
    for item in args.pay or []:
        try:
            d, amt = item.split(":")
            pays.append((parse_date(d), int(amt.replace(",", ""))))
        except ValueError:
            sys.exit(f"--pay 는 2025-12-15:3000000 꼴로 적습니다: {item}")
    pays.sort()
    principal, unpaid, cursor, rows = Fraction(args.principal), 0, start, []
    for d, amt in pays:
        if d < cursor:
            sys.exit(f"변제일 {d}이 직전 계산 구간보다 앞섭니다. 같은 날 변제는 합쳐서 넣으십시오.")
        parts = []
        for s, e, r in rate_segments(rates, cursor, d):
            days, exact = accrue(principal, r, s, e)
            parts.append({"기간": f"{kdate(s)} ~ {kdate(e)}", "일수": days, "이율": r,
                          "금액": int(exact)})                 # 구간마다 원 미만 버림
        accrued = sum(p["금액"] for p in parts)
        due = unpaid + accrued
        to_interest = min(amt, due)
        to_principal = amt - to_interest
        unpaid = due - to_interest
        before = int(principal)
        principal -= to_principal
        rows.append({"변제일": kdate(d), "변제액": amt, "원금(변제 전)": before, "구간": parts,
                     "발생 이자·지연손해금": accrued, "이자 충당": to_interest,
                     "원금 충당": to_principal, "남은 원금": int(principal), "남은 이자": unpaid})
        cursor = d + DAY
        if principal <= 0:
            break
    result = {"충당표": rows, "남은 원금": int(principal), "충당되지 않은 이자": unpaid,
              "다음 기산일": kdate(cursor)}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(f"처음 원금 {won(args.principal)}, 기산일 {kdate(start)}, 이율 "
          + ", ".join(f"{kdate(d)}부터 연 {r:g}%" for d, r in rates))
    for r in rows:
        print(f"\n■ {r['변제일']} 변제 {won(r['변제액'])}")
        for p in r["구간"]:
            print(f"  {p['기간']} {p['일수']}일: {won(r['원금(변제 전)'])} × 연 {p['이율']:g}% × "
                  f"{p['일수']}/365 = {won(p['금액'])}")
        if len(r["구간"]) > 1:
            print(f"  합계 {won(r['발생 이자·지연손해금'])}")
        print(f"  이자·지연손해금에 {won(r['이자 충당'])}, 원금에 {won(r['원금 충당'])} 충당")
        print(f"  남은 원금 {won(r['남은 원금'])}, 남은 이자 {won(r['남은 이자'])}")
    print(f"\n남은 원금 {won(result['남은 원금'])}"
          + (f", 충당되지 않은 이자 {won(unpaid)}" if unpaid else "")
          + f" — 이후 지연손해금은 {result['다음 기산일']}부터 계산")
    if principal < 0:
        print("원금보다 많이 변제되었습니다. 입력값을 확인하십시오.")
    print("\n합의가 없을 때의 법정 순서(비용 → 이자 → 원본, 민법 제479조)로 충당하였고, 지연손해금은 이자와 같이 "
          "원본보다 먼저 충당하였다. 변제일 당일까지의 이자를 계산하고 다음 날부터 새 구간으로 센다. "
          "금액은 이율이 같은 구간마다 원 미만을 버렸다. 비용이 있거나 충당 합의가 있으면 따로 계산한다.")


def main():
    ap = argparse.ArgumentParser(description="소장 금액 계산기")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stamp", help="인지액")
    s.add_argument("amount", type=int, help="소송목적의 값(원)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_stamp)
    i = sub.add_parser("interest", help="이자·지연손해금")
    i.add_argument("principal", type=int, help="원금(원)")
    i.add_argument("rate", type=float, help="연이율(%%)")
    i.add_argument("start", help="시작일 YYYY-MM-DD")
    i.add_argument("end", help="끝일 YYYY-MM-DD")
    i.add_argument("--json", action="store_true")
    i.set_defaults(func=cmd_interest)
    g = sub.add_parser("ledger", help="일부 변제의 충당 계산")
    g.add_argument("principal", type=int, help="원금(원)")
    g.add_argument("rate", type=float, help="처음 연이율(%%)")
    g.add_argument("start", help="이자 기산일 YYYY-MM-DD")
    g.add_argument("--rate-from", action="append", help="구간 나눔·이율 변경 YYYY-MM-DD:이율")
    g.add_argument("--pay", action="append", help="변제 YYYY-MM-DD:금액 (여러 번 쓸 수 있음)")
    g.add_argument("--json", action="store_true")
    g.set_defaults(func=cmd_ledger)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
