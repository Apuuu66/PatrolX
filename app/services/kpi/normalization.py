"""测量单元与指标的名称归一化（FR-010、FR-038）。

归一化规则来自规格：NFC → 去首尾成对引号 → 全角转半角 → 合并连续空白并去首尾 →
``casefold``。列名归一化在此基础上进一步去掉括号内的计量单位与全部标点/空白，
用于「单元 + 归一化列名」的指标身份。
"""

from __future__ import annotations

import re
import unicodedata

_UNIT_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,63}$")
_QUOTE_PAIRS: tuple[tuple[str, str], ...] = (
    ('"', '"'),
    ("'", "'"),
    ("“", "”"),
    ("‘", "’"),
)
_WHITESPACE_RE = re.compile(r"\s+")
_COLUMN_NOISE_RE = re.compile(r"[\s\W_]+", re.UNICODE)

_UNIT_CODE_ALNUM_RE = re.compile(r"[^a-z0-9_]+")


def _strip_paired_quotes(text: str) -> str:
    """去掉首尾空白后反复剥离成对引号，直到不再变化。"""
    current = text.strip()
    while len(current) >= 2:
        for opening, closing in _QUOTE_PAIRS:
            if current.startswith(opening) and current.endswith(closing):
                current = current[1:-1].strip()
                break
        else:
            break
    return current


def normalize_name(raw: str | None) -> str:
    """按规格顺序归一化测量单元名称，空值返回空字符串。"""
    if raw is None:
        return ""
    current = unicodedata.normalize("NFC", raw)
    current = _strip_paired_quotes(current)
    # NFKC 同时完成全角转半角；不引入其他兼容折叠，避免破坏中文与全角引号。
    current = unicodedata.normalize("NFKC", current)
    current = _WHITESPACE_RE.sub(" ", current).strip()
    return current.casefold()


def normalize_column_name(raw: str | None) -> str:
    """归一化指标列名：去括号内计量单位、标点、空白并小写。"""
    if raw is None:
        return ""
    current = unicodedata.normalize("NFKC", raw.strip())
    current = re.sub(r"[（(].*?[）)]", "", current)
    current = _COLUMN_NOISE_RE.sub("", current)
    return current.casefold()


def is_valid_unit_code(code: str) -> bool:
    """校验单元编码格式：小写字母/数字开头，仅含小写字母、数字与下划线。"""
    return bool(_UNIT_CODE_RE.fullmatch(code))


def suggest_unit_code(name: str, *, existing: set[str] | None = None) -> str:
    """根据单元英文名生成建议编码；冲突时追加 ``_2``、``_3``。"""
    base = _UNIT_CODE_ALNUM_RE.sub("_", name.casefold()).strip("_")
    base = re.sub(r"_{2,}", "_", base)
    if not base:
        base = "unit"
    elif base[0].isdigit():
        base = f"u_{base}"
    base = base[:64].rstrip("_") or "unit"
    used = existing or set()
    candidate = base
    suffix = 1
    while candidate in used or not is_valid_unit_code(candidate):
        suffix += 1
        stem = base[: 64 - len(f"_{suffix}")].rstrip("_") or "unit"
        candidate = f"{stem}_{suffix}"
    return candidate
