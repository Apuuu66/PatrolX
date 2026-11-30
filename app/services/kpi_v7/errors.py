"""KPI v7 业务错误；API 层负责映射为统一 Error 响应。"""

from __future__ import annotations


class KpiConfigError(Exception):
    """携带稳定错误码的配置业务错误。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        detail: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail
