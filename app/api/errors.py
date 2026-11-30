"""API 层统一业务错误。"""

from __future__ import annotations

from fastapi.exceptions import RequestValidationError


class AppError(Exception):
    """可安全映射为统一错误响应的业务异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        detail: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.detail = detail


def validation_detail(exc: RequestValidationError) -> dict[str, object]:
    """将 FastAPI 请求校验错误转换为统一 ``detail``。"""
    errors = [
        {
            "loc": [str(item) for item in error.get("loc", [])],
            "msg": str(error.get("msg", "校验失败")),
            "type": str(error.get("type", "value_error")),
        }
        for error in exc.errors()
    ]
    return {"errors": errors}
