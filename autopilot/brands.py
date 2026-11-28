"""브랜드 목록을 모아 뉴스 제목에서 브랜드명을 찾아냅니다."""
from __future__ import annotations

import re
from dataclasses import dataclass

HANGUL = re.compile(r"[가-힣]")
PARTICLES = set("이가은는을를의와과도에서로랑만")


@dataclass
class Brand:
    name: str
    category: str      # food / beauty
    tier: int          # 1 = 집중 감시, 2 = 공정위 전체 목록
    patterns: list[str]
    watch_url: str = ""
    sub: str = ""      # 업종 중분류 (치킨, 커피 등)


class BrandIndex:
    def __init__(self, brands: list[Brand]):
        self.brands = brands
        # 긴 표기부터 검사해야 '교촌치킨'이 '교촌'보다 먼저 잡힘
        pairs = [(p, b) for b in brands for p in b.patterns]
        self._pairs = sorted(pairs, key=lambda x: -len(x[0]))

    @classmethod
    def from_config(cls, brands_cfg: dict, ftc_cfg: dict) -> "BrandIndex":
        exclude = set(brands_cfg.get("exclude_brands") or [])
        out: list[Brand] = []
        names: set[str] = set()
        for cat in ("food", "beauty"):
            for item in (brands_cfg.get(cat) or {}).get("tier1") or []:
                name = str(item["name"]).strip()
                if name in exclude:
                    continue
                pats = [name] + [str(a).strip() for a in item.get("aliases") or []]
                out.append(Brand(name, cat, 1, pats, item.get("watch_url") or ""))
                names.update(p.lower() for p in pats)
        for item in ftc_cfg.get("brands") or []:
            name = str(item["name"]).strip()
            if name in exclude or name.lower() in names:
                continue
            out.append(Brand(name, "food", 2, [name], sub=item.get("category") or ""))
            names.add(name.lower())
        return cls(out)

    def tier1(self, category: str) -> list[Brand]:
        return [b for b in self.brands if b.tier == 1 and b.category == category]

    def match(self, text: str) -> list[Brand]:
        """텍스트에 등장하는 브랜드를 찾습니다 (중복 없이, 등장 순서 무관)."""
        found: list[Brand] = []
        taken: list[tuple[int, int]] = []
        low = text.lower()
        for pat, brand in self._pairs:
            if brand in found:
                continue
            for m in re.finditer(re.escape(pat.lower()), low):
                s, e = m.span()
                if any(s < te and e > ts for ts, te in taken):
                    continue  # 더 긴 브랜드명에 이미 포함된 부분
                if _boundary_ok(low, s, e, pat):
                    found.append(brand)
                    taken.append((s, e))
                    break
        return found


def _boundary_ok(text: str, s: int, e: int, pat: str) -> bool:
    before = text[s - 1] if s > 0 else " "
    after = text[e] if e < len(text) else " "
    if re.fullmatch(r"[0-9a-z&]+", pat.lower()):
        # 영문 브랜드(KFC, BBQ, 3CE)는 앞뒤가 영문/숫자가 아니어야 함
        return not re.match(r"[0-9a-z]", before) and not re.match(r"[0-9a-z]", after)
    if len(pat) <= 2:
        # 짧은 한글 이름은 앞 글자가 한글이면 다른 단어의 일부일 가능성이 큼
        # (예: '공차'는 잡고 '공차기'는 거름 / '교촌에서'처럼 조사가 붙는 건 허용)
        if HANGUL.match(before):
            return False
        return not HANGUL.match(after) or after in PARTICLES
    return True
