"""근거 카드 미리보기 이미지. 웹 화면이 나오기 전 발표·검토용.

clusters/<id>.json 하나를 받아 관계 그래프 · 시간 타임라인 · 신호별 점수 · 문장 유사도 비교를 한 장에 그린다.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

INK, ACC, VID, MUTED = "#1d1d2b", "#1F06AC", "#E8A79A", "#8a8d99"


def _font():
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    for name in ("Malgun Gothic", "AppleGothic", "NanumGothic", "Noto Sans CJK KR", "Noto Sans KR"):
        if any(name in f.name for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False


def render(card: dict | str | Path, path: str | Path, hide_product: bool = True) -> str:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _font()
    if not isinstance(card, dict):
        card = json.loads(Path(card).read_text(encoding="utf-8"))
    product = "제품 A" if hide_product else card["product"]

    fig = plt.figure(figsize=(12, 7.2), dpi=180)
    gs = fig.add_gridspec(2, 3, height_ratios=[1.25, 1], width_ratios=[1.3, 1.3, 1], hspace=0.45, wspace=0.3)
    s = card["summary"]
    fig.suptitle(
        f"{card['cluster_id']} · {product} · 의심 점수 {card['suspicion_score']:.2f} (순위 {card['rank']}) — 댓글 {s['n_comments']} · 계정 {s['n_accounts']} · 영상 {s['n_videos']}",
        x=0.02, ha="left", fontsize=13, color=INK, fontweight="bold",
    )

    # 1) 관계 그래프: 왼쪽 계정, 오른쪽 영상
    ax = fig.add_subplot(gs[0, :2])
    accs = [n for n in card["graph"]["nodes"] if n["type"] == "account"]
    vids = [n for n in card["graph"]["nodes"] if n["type"] == "video"]
    pos = {}
    for i, n in enumerate(accs):
        pos[n["id"]] = (0.0, 1 - (i + 0.5) / len(accs))
    for i, n in enumerate(vids):
        pos[n["id"]] = (1.0, 1 - (i + 0.5) / len(vids))
    for e in card["graph"]["edges"]:
        (x1, y1), (x2, y2) = pos[e["source"]], pos[e["target"]]
        if e["type"] == "comment":
            ax.plot([x1, x2], [y1, y2], color=ACC, alpha=0.35, lw=1 + e["count"])
        else:
            ax.annotate("", xy=(x2 - 0.02, y2), xytext=(x1 - 0.02, y1),
                        arrowprops=dict(arrowstyle="->", color=VID, lw=1.2, connectionstyle="arc3,rad=0.5"))
    for n in accs:
        x, y = pos[n["id"]]
        repeat = n["repeat_focused"]
        ax.scatter([x], [y], s=min(260, 2600 / len(accs)), color=ACC if repeat else "#C9CCD6", zorder=3)
        ax.text(x - 0.05, y, n["id"], ha="right", va="center", fontsize=9, color=INK)
    for n in vids:
        x, y = pos[n["id"]]
        ax.scatter([x], [y], s=min(260, 2600 / len(vids)), marker="s", color=VID, zorder=3)
        ax.text(x + 0.05, y, n["id"], ha="left", va="center", fontsize=9, color=INK)
    ax.set_xlim(-0.35, 1.35)
    ax.set_ylim(-0.05, 1.05)
    ax.axis("off")
    ax.set_title("관계 그래프 — 진한 점: 이 제품을 여러 영상에서 반복 언급한 계정, 선 굵기: 댓글 수, 주황 화살표: 답글", fontsize=10, loc="left", color=MUTED)

    # 2) 신호별 점수
    ax = fig.add_subplot(gs[0, 2])
    sig = card["signals"]
    names = [v["label"] for v in sig.values()][::-1]
    vals = [v["score"] for v in sig.values()][::-1]
    mets = [v["met"] for v in sig.values()][::-1]
    ax.barh(names, vals, color=[ACC if m else "#C9CCD6" for m in mets])
    for i, v in enumerate(vals):
        inside = v > 0.8
        ax.text(v - 0.03 if inside else v + 0.03, i, f"{v:.2f}", va="center", ha="right" if inside else "left",
                fontsize=10, color="white" if inside else INK)
    ax.set_xlim(0, 1)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    ax.set_title("신호별 점수 (진한 막대: 기준 충족)", fontsize=10, loc="left", color=MUTED)

    # 3) 시간 타임라인
    ax = fig.add_subplot(gs[1, :2])
    tl = card["timeline"]
    hmin, hmax = 0.0, 1.0
    for i, v in enumerate(tl):
        y = len(tl) - 1 - i
        hs = [pt["hours_after_upload"] for pt in v["points"] if pt["hours_after_upload"] is not None]
        hmin, hmax = min([hmin, *hs]), max([hmax, *hs])
        ax.scatter(hs, [y] * len(hs), s=50, color=ACC, zorder=3)
        ax.axhline(y, color="#eee", lw=1, zorder=1)
    early = card.get("early_hours", 6)
    ax.axvspan(0, early, color="#FBEDEA", zorder=0)
    ax.text(0.1, len(tl) - 0.45, f"업로드 후 {early:g}시간", fontsize=8, color="#c0705f")
    ax.set_yticks(range(len(tl)), [v["video"] for v in tl][::-1])
    ax.set_xlim(hmin - 0.5, max(12, hmax * 1.1))
    ax.set_ylim(-0.6, len(tl) - 0.3)
    ax.set_xlabel("업로드 후 경과 시간 (시간)", fontsize=9)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    ax.set_title("시간 동시성 타임라인 — " + sig["time"]["evidence"].split(",")[0], fontsize=10, loc="left", color=MUTED)

    # 4) 문장 유사도 비교 (가장 비슷한 쌍)
    ax = fig.add_subplot(gs[1, 2])
    ax.axis("off")
    ax.set_title("문장 유사도 비교 (가장 비슷한 쌍)", fontsize=10, loc="left", color=MUTED)
    if card["similar_pairs"]:
        pr = card["similar_pairs"][0]

        y = 0.95
        for side in ("a", "b"):
            body = pr[side]["text_redacted"] if hide_product else pr[side]["text"]
            txt = "\n".join(textwrap.wrap(f"{pr[side]['account']}: {body}", 24))
            ax.text(0, y, txt, va="top", fontsize=9, color=INK, family=plt.rcParams["font.family"],
                    parse_math=False,  # 댓글의 $...$를 수식으로 읽지 않는다
                    bbox=dict(boxstyle="round,pad=0.5", fc="#F4F3FD", ec="none"))
            y -= 0.45
        ax.text(0, 0.02, f"틀 유사도 {pr['similarity']:.2f} (1에 가까울수록 같은 틀)", fontsize=9, color=ACC)

    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)
