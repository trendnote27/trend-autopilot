"""
공정거래위원회 가맹정보(정보공개서) 데이터를 읽어 '외식 브랜드 전체 목록'을 만듭니다.

사용법
------
1) 공공데이터포털(data.go.kr)에서 공정거래위원회 가맹정보 데이터를 받습니다.
   - 추천: "공정거래위원회_(AI친화)가맹정보_브랜드 가맹사업자 통합정보 외식업종 현황"
     또는 "브랜드별 가맹점/직영점 집계" 데이터
   - API 응답(JSON)을 저장한 파일, 또는 CSV/엑셀 파일 모두 됩니다.
2) 파일을 data/ftc_raw/ 폴더에 넣고 실행:
       python tools/import_ftc.py --min-stores 30
3) data/brands_ftc.yaml 이 생성되고, 다음 수집부터 자동 반영됩니다.

데이터는 1년에 한 번 갱신되므로 1년에 한 번만 다시 돌리면 됩니다.
컬럼 이름이 조금 달라도 '브랜드명', '업종', '가맹점수'가 들어간 열을 자동으로 찾습니다.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

BRAND_KEYS = ["브랜드명", "영업표지", "brandnm", "brand_nm", "brandname", "brand"]
LCLASS_KEYS = ["업종대분류", "대분류", "indutylclas", "lclas", "업종"]
MCLASS_KEYS = ["업종중분류", "중분류", "indutymlsfc", "mlsfc", "mclas"]
STORE_KEYS = ["가맹점수", "frcscnt", "frcs_cnt", "frcsstorecnt"]
TOTAL_KEYS = ["전체가맹점직영점수", "전체매장수", "총매장수", "totcnt"]
YEAR_KEYS = ["가맹사업기준년도", "기준년도", "yr", "year"]

# 뉴스 제목에서 오탐을 내기 쉬운 일반 단어 (브랜드명이 이 단어와 같으면 제외)
GENERIC = {
    "치킨", "커피", "피자", "버거", "떡볶이", "김밥", "족발", "보쌈", "국밥", "카페",
    "베이커리", "분식", "한식", "중식", "일식", "도시락", "삼겹살", "맥주", "호프",
    "디저트", "빙수", "샐러드", "토스트", "핫도그", "만두", "냉면", "곱창", "마라탕",
    "짬뽕", "돈까스", "돈가스", "우동", "라멘", "스시", "초밥", "타코", "와플", "도넛",
    "아이스크림", "주스", "생과일", "밥", "면", "고기", "포차", "이자카야", "한끼", "맛집",
}


def _norm(k: str) -> str:
    return str(k).replace(" ", "").replace("_", "").lower()


def _find(cols: list[str], keys: list[str], avoid: list[str] | None = None) -> str | None:
    avoid = [_norm(a) for a in (avoid or [])]
    for key in keys:
        nk = _norm(key)
        for c in cols:
            nc = _norm(c)
            if nk in nc and not any(a in nc for a in avoid):
                return c
    return None


def _rows_from_json(obj) -> list[dict]:
    """data.go.kr 응답 구조가 제각각이라, 안쪽의 '딕셔너리 리스트'를 찾아 꺼냅니다."""
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        return obj
    if isinstance(obj, dict):
        for v in obj.values():
            r = _rows_from_json(v)
            if r:
                return r
    if isinstance(obj, list):
        out = []
        for v in obj:
            out.extend(_rows_from_json(v))
        return out
    return []


def read_rows(path: Path) -> list[dict]:
    suffix = path.suffix.lower()
    raw = path.read_bytes()
    if suffix == ".json":
        return _rows_from_json(json.loads(raw.decode("utf-8-sig")))
    if suffix in (".csv", ".txt"):
        for enc in ("utf-8-sig", "cp949", "euc-kr"):
            try:
                text = raw.decode(enc)
                return list(csv.DictReader(io.StringIO(text)))
            except UnicodeDecodeError:
                continue
        raise ValueError(f"인코딩을 알 수 없어요: {path.name}")
    if suffix in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError:
            sys.exit("엑셀 파일은 openpyxl이 필요해요:  pip install openpyxl  (또는 CSV로 저장해서 넣어주세요)")
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        it = ws.iter_rows(values_only=True)
        header = [str(h) if h is not None else "" for h in next(it)]
        return [dict(zip(header, r)) for r in it]
    print(f"  - 건너뜀(지원하지 않는 형식): {path.name}")
    return []


def to_int(v) -> int:
    try:
        return int(float(str(v).replace(",", "").strip() or 0))
    except ValueError:
        return 0


def build(rows: list[dict], min_stores: int, industry_word: str) -> list[dict]:
    if not rows:
        return []
    cols = list(rows[0].keys())
    c_brand = _find(cols, BRAND_KEYS, avoid=["관리번호", "번호", "id", "no"])
    c_l = _find(cols, LCLASS_KEYS, avoid=["중분류", "소분류", "mlsfc", "sclas"])
    c_m = _find(cols, MCLASS_KEYS)
    c_store = _find(cols, STORE_KEYS, avoid=["직영", "전체"])
    c_total = _find(cols, TOTAL_KEYS)
    c_year = _find(cols, YEAR_KEYS)
    print(f"  · 인식한 열 → 브랜드: {c_brand} / 업종대분류: {c_l} / 중분류: {c_m} / 가맹점수: {c_store or c_total} / 연도: {c_year}")
    if not c_brand:
        sys.exit("브랜드명 열을 찾지 못했어요. 파일의 열 이름을 확인해 주세요.")

    best: dict[str, dict] = {}
    for r in rows:
        name = str(r.get(c_brand) or "").strip()
        if not name:
            continue
        if c_l and industry_word and industry_word not in str(r.get(c_l) or ""):
            continue
        stores = to_int(r.get(c_store)) if c_store else to_int(r.get(c_total)) if c_total else 0
        year = to_int(r.get(c_year)) if c_year else 0
        prev = best.get(name)
        # 같은 브랜드가 여러 연도/지역으로 나오면: 최신 연도 우선, 같은 연도면 합산(지역별 데이터 대응)
        if prev is None or year > prev["year"]:
            best[name] = {"name": name, "stores": stores, "year": year,
                          "category": str(r.get(c_m) or "").strip() if c_m else ""}
        elif year == prev["year"]:
            prev["stores"] += stores

    out = []
    for b in best.values():
        if b["stores"] < min_stores:
            continue
        if b["name"] in GENERIC or len(b["name"]) < 2:
            continue
        out.append(b)
    out.sort(key=lambda b: -b["stores"])
    return out


def main():
    ap = argparse.ArgumentParser(description="공정위 가맹정보 → 외식 브랜드 목록")
    ap.add_argument("--src", default=str(ROOT / "data" / "ftc_raw"), help="원본 파일 폴더")
    ap.add_argument("--min-stores", type=int, default=30, help="이 숫자 이상 가맹점이 있는 브랜드만 (기본 30)")
    ap.add_argument("--industry", default="외식", help="업종대분류 필터 (기본: 외식)")
    ap.add_argument("--out", default=str(ROOT / "data" / "brands_ftc.yaml"))
    a = ap.parse_args()

    src = Path(a.src)
    files = sorted(p for p in src.glob("*") if p.is_file())
    if not files:
        sys.exit(f"{src} 폴더에 공정위 데이터 파일을 넣어주세요.")
    merged: dict[str, dict] = {}
    for f in files:
        print(f"읽는 중: {f.name}")
        # 파일마다 열 이름이 다를 수 있어 파일별로 처리한 뒤 합칩니다
        for b in build(read_rows(f), a.min_stores, a.industry):
            prev = merged.get(b["name"])
            if prev is None or (b["year"], b["stores"]) > (prev["year"], prev["stores"]):
                merged[b["name"]] = b
    brands = sorted(merged.values(), key=lambda b: -b["stores"])
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fp:
        yaml.safe_dump({"source": "공정거래위원회 가맹정보", "min_stores": a.min_stores,
                        "count": len(brands), "brands": brands},
                       fp, allow_unicode=True, sort_keys=False)
    print(f"\n완료: 외식 브랜드 {len(brands)}개 → {a.out}")
    for b in brands[:10]:
        print(f"  {b['name']} ({b['stores']}개, {b['category']})")


if __name__ == "__main__":
    main()
