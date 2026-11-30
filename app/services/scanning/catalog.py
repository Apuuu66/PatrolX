"""任务最终可巡检文件的两阶段清单。

阶段一 ``build`` 只读取并校验 manifest v5，建立路径索引，不读取任何业务
文件内容，也不对 catalog 条目执行 ``stat`` 或 SHA-256。阶段二
``resolve_verified`` 只对最终选中的路径执行链接/越界检查、``stat`` 和摘要
校验；范围外路径在触碰文件系统前即被拒绝。
"""

from __future__ import annotations

import stat
from dataclasses import dataclass, field
from pathlib import Path

from app.services.extraction.manifest import ManifestV5Error, read_manifest, sha256_file
from app.services.scanning.matcher import match_paths


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """manifest catalog 中单个文件的结构化索引项。"""

    relative: Path
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class TaskFileCatalog:
    """任务现场只读文件清单；只信任 manifest v5 的 catalog。"""

    root: Path
    _entries: tuple[CatalogEntry, ...]
    _index: dict[str, CatalogEntry] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_index", {entry.relative.as_posix(): entry for entry in self._entries})

    @classmethod
    def build(cls, data_dir: Path) -> TaskFileCatalog:
        """从已发布 manifest v5 建立路径索引，不读取业务文件。

        manifest 结构校验（含 catalog 顺序、相对路径和 target root）由
        ``read_manifest`` 完成；文件存在性、链接、大小和 SHA-256 延迟到
        ``resolve_verified``。
        """
        if data_dir.is_symlink():
            raise ManifestV5Error(f"任务目录不得是链接: {data_dir}")
        root = data_dir.resolve()
        manifest = read_manifest(root)
        entries = tuple(
            CatalogEntry(
                relative=Path(item["path"]),
                sha256=str(item["sha256"]),
                size=int(item["size"]),
            )
            for item in manifest["catalog"]
        )
        return cls(root=root, _entries=entries)

    @staticmethod
    def _validate_regular_file_chain(root: Path, relative: Path) -> None:
        """拒绝 catalog 路径任一段为链接，避免 manifest 之外的现场泄漏。"""
        if relative.is_absolute() or ".." in relative.parts:
            raise ManifestV5Error(f"catalog 路径越界: {relative.as_posix()}")
        current = root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ManifestV5Error(f"catalog 路径包含链接: {relative.as_posix()}")

    def paths(self) -> list[Path]:
        """返回稳定排序的相对路径副本。"""
        return [entry.relative for entry in self._entries]

    def match(self, source_patterns: list[str]) -> list[Path]:
        """按规则声明执行 `re.fullmatch()` 并返回稳定排序匹配集。"""
        return match_paths(self.paths(), source_patterns)

    def entry(self, relative: Path) -> CatalogEntry | None:
        """返回 manifest 索引项；不触碰文件系统。"""

        return self._index.get(relative.as_posix())

    def resolve(self, relative: Path) -> Path:
        """将相对路径解析到任务根内；拒绝越界、链接或未发布路径。"""
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"匹配路径越界: {relative.as_posix()}")
        if relative.as_posix() not in self._index:
            raise ValueError(f"路径不在任务文件清单中: {relative.as_posix()}")
        self._validate_regular_file_chain(self.root, relative)
        resolved = (self.root / relative).resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError(f"匹配路径越界: {relative.as_posix()}")
        return resolved

    def resolve_verified(self, relative: Path) -> Path:
        """对最终选中路径执行安全检查、``stat`` 与 SHA-256 校验。

        范围外路径在触碰文件系统前抛出 ``ValueError``；链接、缺失、非普通
        文件、大小或摘要不一致抛出 ``ManifestV5Error``。
        """
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"匹配路径越界: {relative.as_posix()}")
        entry = self._index.get(relative.as_posix())
        if entry is None:
            raise ValueError(f"路径不在任务文件清单中: {relative.as_posix()}")
        self._validate_regular_file_chain(self.root, relative)
        path = self.root / relative
        try:
            stat_result = path.stat(follow_symlinks=False)
        except OSError as exc:
            raise ManifestV5Error(f"无法读取 catalog 文件: {relative.as_posix()}") from exc
        if not stat.S_ISREG(stat_result.st_mode):
            raise ManifestV5Error(f"catalog 条目不是普通文件: {relative.as_posix()}")
        if stat_result.st_size != entry.size:
            raise ManifestV5Error(f"catalog 文件摘要或大小不一致: {relative.as_posix()}")
        if sha256_file(path) != entry.sha256:
            raise ManifestV5Error(f"catalog 文件摘要或大小不一致: {relative.as_posix()}")
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise ManifestV5Error(f"catalog 路径越界: {relative.as_posix()}")
        return resolved
