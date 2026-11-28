"""네이버 블로그용 '원고 꾸러미'를 만듭니다.

꾸러미 = naver_post.html (브라우저로 열어 전체 복사 → 스마트에디터에 붙여넣기)
       + naver_post.txt (서식 없는 버전)
       + card_XX.jpg (블로그 본문 사진으로 사용)
       + 확인할_항목.txt
모두 묶어 package.zip 으로 텔레그램에 보내 드립니다.
"""
from __future__ import annotations

import html
import re
import zipfile
from pathlib import Path


def _p(text: str) -> str:
    out = []
    for para in str(text or "").split("\n\n"):
        para = html.escape(para.strip()).replace("\n", "<br>")
        para = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", para)
        if para:
            out.append(f"<p>{para}</p>")
    return "\n".join(out)


def _img_marker(n: int) -> str:
    return (f'<div class="img">📷 여기에 <b>card_{n:02d}.jpg</b> 넣기</div>')


def build(post: dict, images: list[Path], out_dir: Path, footer: str = "") -> Path:
    b = post["blog"]
    n_img = len(images)
    parts: list[str] = []
    txt: list[str] = []

    parts.append(_p(b.get("intro", "")))
    txt.append(b.get("intro", ""))
    if n_img:
        parts.append(_img_marker(1))
        txt.append("[사진: card_01.jpg]")

    if b.get("summary"):
        rows = "".join(f"<tr><th>{html.escape(str(r.get('label','')))}</th><td>{html.escape(str(r.get('value','')))}</td></tr>"
                       for r in b["summary"])
        parts.append(f'<h3>📌 한눈에 보기</h3><table class="sum">{rows}</table>')
        txt.append("📌 한눈에 보기\n" + "\n".join(f"- {r.get('label')}: {r.get('value')}" for r in b["summary"]))

    # 소제목마다 정보 카드(2번째 이미지부터)를 하나씩 배치
    for i, sec in enumerate(b.get("sections") or []):
        parts.append(f"<h3>{html.escape(sec.get('heading', ''))}</h3>")
        img_no = i + 2
        if img_no < n_img:  # 마지막 이미지(마무리 카드)는 본문에 넣지 않음
            parts.append(_img_marker(img_no))
        parts.append(_p(sec.get("body", "")))
        txt.append(f"■ {sec.get('heading', '')}" + (f"\n[사진: card_{img_no:02d}.jpg]" if img_no < n_img else "")
                   + f"\n{sec.get('body', '')}")

    if b.get("tips"):
        lis = "".join(f"<li>{html.escape(t)}</li>" for t in b["tips"])
        parts.append(f"<h3>💡 알아두면 좋은 점</h3><ul>{lis}</ul>")
        txt.append("💡 알아두면 좋은 점\n" + "\n".join(f"- {t}" for t in b["tips"]))

    parts.append(_p(b.get("outro", "")))
    txt.append(b.get("outro", ""))

    srcs = post.get("sources") or []
    if srcs:
        links = "<br>".join(f'출처: {html.escape(s.get("title",""))} ({html.escape(s.get("url",""))})' for s in srcs)
        parts.append(f'<p class="src">{links}</p>')
        txt.append("\n".join(f"출처: {s.get('title','')} ({s.get('url','')})" for s in srcs))
    if footer:
        parts.append(f'<p class="src">{html.escape(footer)}</p>')
        txt.append(footer)

    tags = " ".join(f"#{t.lstrip('#')}" for t in b.get("tags") or [])
    title = b.get("title", "")
    body_html = "\n".join(parts)

    page = f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
 body {{ max-width: 760px; margin: 40px auto; padding: 0 20px; font-family: 'Noto Sans KR', sans-serif; line-height: 1.8; color: #222; }}
 .guide {{ background: #F1F8E9; border: 1px solid #C5E1A5; padding: 14px 18px; border-radius: 10px; font-size: 14px; }}
 .copybox {{ border: 2px dashed #bbb; padding: 10px 14px; border-radius: 8px; margin: 8px 0 24px; }}
 h1 {{ font-size: 24px; }} h3 {{ font-size: 19px; margin-top: 32px; }}
 .img {{ background: #FFF3E0; color: #E65100; padding: 18px; text-align: center; border-radius: 8px; margin: 16px 0; }}
 table.sum {{ border-collapse: collapse; width: 100%; }} table.sum th, table.sum td {{ border: 1px solid #ddd; padding: 8px 12px; text-align: left; }}
 table.sum th {{ background: #fafafa; width: 90px; }}
 .src {{ font-size: 13px; color: #777; }} .tags {{ color: #1E88E5; }}
</style></head><body>
<div class="guide"><b>사용법</b> ① 아래 제목을 네이버 제목칸에 복사 ② '본문' 상자 안을 드래그해 전체 복사 → 스마트에디터에 붙여넣기
③ 주황색 📷 자리에 같은 폴더의 사진을 넣고 안내 문구는 지우기 ④ 태그를 태그칸에 붙여넣기 ⑤ <b>확인할_항목.txt</b>를 원문과 대조한 뒤 발행</div>
<h4>제목</h4><div class="copybox"><h1>{html.escape(title)}</h1></div>
<h4>본문</h4><div class="copybox">
{body_html}
</div>
<h4>태그</h4><div class="copybox tags">{html.escape(tags)}</div>
</body></html>"""

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "naver_post.html").write_text(page, encoding="utf-8")
    (out_dir / "naver_post.txt").write_text(f"[제목]\n{title}\n\n[본문]\n" + "\n\n".join(txt) + f"\n\n[태그]\n{tags}\n",
                                           encoding="utf-8")
    checks = post.get("check_items") or ["(없음)"]
    (out_dir / "확인할_항목.txt").write_text("발행 전에 원문과 대조해 주세요\n\n" + "\n".join(f"□ {c}" for c in checks),
                                       encoding="utf-8")
    (out_dir / "instagram_caption.txt").write_text(post.get("final_caption") or post.get("instagram_caption", ""), encoding="utf-8")

    zpath = out_dir / "package.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("naver_post.html", "naver_post.txt", "확인할_항목.txt", "instagram_caption.txt"):
            z.write(out_dir / name, name)
        for img in images:
            z.write(img, img.name)
    return zpath
