"""KPI v7 文档口径看护：防止架构、数据模型、机制与设计文档回退到旧 v6 口径。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# 每份文档按职责必须出现的 v7 口径；全部术语合并必须覆盖，避免单文档遗漏关键契约。
DOC_REQUIRED_TERMS: dict[str, tuple[str, ...]] = {
    "docs/architecture.md": (
        "config-snapshot.json",
        "current.json",
        "publish-commit.json",
        "/api/v7/kpi",
        "legacy-cleanup-allowlist.json",
    ),
    "docs/data-model.md": (
        "config-snapshot.json",
        "current.json",
        "publish-commit.json",
        "pod_metric_unit",
        "container_metric_unit",
        "legacy-cleanup-allowlist.json",
    ),
    "docs/design/mechanisms.md": (
        "config-snapshot.json",
        "current.json",
        "publish-commit.json",
        "pod_metric_unit",
        "container_metric_unit",
        "legacy-cleanup-allowlist.json",
    ),
    "docs/design/DESIGN.md": (
        "v7",
        "attention",
        "team_focus",
        "no_baseline",
        "data_error",
        "unjudgeable",
        "revision",
    ),
}
ALL_REQUIRED_TERMS = tuple(
    sorted(
        {term for terms in DOC_REQUIRED_TERMS.values() for term in terms}
        | {"pod_metric_unit", "container_metric_unit", "/api/v7/kpi"}
    )
)
PROHIBITED_PHRASES = (
    "task_kpi_",
    "7 日趋势",
    "7日趋势",
    "v6 快照",
    "/api/v6/kpi",
    "task_kpi_metric_results_v6",
    "network_element_type + measurement_unit_id",
    "KPI 最终结果、日聚合",
)
RETIREMENT_MARKERS = ("退役", "退出", "不再是", "不再", "旧")


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _blocks(text: str) -> list[tuple[int, str]]:
    """按空行切分为块，返回 (起始行号, 块文本)；标题与正文保持独立块。"""
    blocks: list[tuple[int, str]] = []
    line_number = 1
    for block in re.split(r"\n[ \t]*\n", text):
        blocks.append((line_number, block))
        line_number += block.count("\n") + 2
    return blocks


@pytest.mark.parametrize("relative", sorted(DOC_REQUIRED_TERMS))
def test_v7_docs_keep_required_terms(relative: str) -> None:
    text = _read(relative)
    for term in DOC_REQUIRED_TERMS[relative]:
        assert term in text, f"{relative} 缺少 v7 关键口径：{term}"


def test_v7_docs_collectively_keep_all_terms() -> None:
    combined = "\n".join(_read(relative) for relative in DOC_REQUIRED_TERMS)
    for term in ALL_REQUIRED_TERMS:
        assert term in combined, f"四份文档合并后仍缺少 v7 关键口径：{term}"


@pytest.mark.parametrize("relative", sorted(DOC_REQUIRED_TERMS))
def test_v7_docs_do_not_describe_retired_v6_semantics(relative: str) -> None:
    blocks = _blocks(_read(relative))
    for index, (line_number, block) in enumerate(blocks):
        for phrase in PROHIBITED_PHRASES:
            if phrase not in block:
                continue
            in_retirement_context = any(marker in block for marker in RETIREMENT_MARKERS)
            if not in_retirement_context and index > 0:
                previous = blocks[index - 1][1]
                # 允许紧邻标题（如“旧结构退役”）作为退役语境。
                in_retirement_context = previous.lstrip().startswith("#") and any(
                    marker in previous for marker in RETIREMENT_MARKERS
                )
            assert in_retirement_context, (
                f"{relative}:{line_number} 仍在描述已退役口径 {phrase!r}：{block.strip().splitlines()[0]}"
            )


@pytest.mark.parametrize("relative", sorted(DOC_REQUIRED_TERMS))
def test_v7_docs_relative_links_resolve(relative: str) -> None:
    doc = ROOT / relative
    for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", _read(relative)):
        clean = target.split("#", 1)[0]
        if not clean or "://" in clean or clean.startswith("mailto:"):
            continue
        assert (doc.parent / clean).resolve().exists(), f"{relative} 存在失效链接：{target}"
