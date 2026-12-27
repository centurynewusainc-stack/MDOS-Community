from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.services.ai_policy import (
    AIExecutionDisabled,
    AIProviderError,
    CloudExportForbidden,
    InvalidAIExecutionPolicy,
    InvalidLocalAIConfiguration,
)


@dataclass(frozen=True)
class BusinessAPIError(Exception):
    code: str
    message: str
    recovery_action: str | None
    status_code: int


def ai_business_error(error: Exception) -> BusinessAPIError:
    if isinstance(error, AIExecutionDisabled):
        return BusinessAPIError(
            code="ai_disabled",
            message="当前组织已禁用 AI",
            recovery_action="open_ai_settings",
            status_code=409,
        )
    if isinstance(error, InvalidLocalAIConfiguration):
        return BusinessAPIError(
            code="local_ai_not_configured",
            message="本地 AI 尚未正确配置",
            recovery_action="open_ai_settings",
            status_code=422,
        )
    if isinstance(error, CloudExportForbidden):
        return BusinessAPIError(
            code="cloud_export_forbidden",
            message="该内容被标记为本地专用，不能发送到 MDOS AI 套餐",
            recovery_action="review_ai_data_boundary",
            status_code=409,
        )
    if isinstance(error, InvalidAIExecutionPolicy):
        return BusinessAPIError(
            code="ai_policy_invalid",
            message="AI 执行设置无效",
            recovery_action="open_ai_settings",
            status_code=422,
        )
    if isinstance(error, AIProviderError):
        return BusinessAPIError(
            code="ai_provider_unavailable",
            message="AI 服务暂时不可用",
            recovery_action="retry_later",
            status_code=503,
        )
    raise TypeError(f"unsupported AI business error: {type(error).__name__}")


def _response(error: BusinessAPIError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={
            "error": {
                "code": error.code,
                "message": error.message,
                "recovery_action": error.recovery_action,
            }
        },
    )


def install_business_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(BusinessAPIError)
    async def handle_business_error(
        _request: Request,
        error: BusinessAPIError,
    ) -> JSONResponse:
        return _response(error)

    async def handle_ai_error(_request: Request, error: Exception) -> JSONResponse:
        return _response(ai_business_error(error))

    for error_type in (
        AIExecutionDisabled,
        InvalidLocalAIConfiguration,
        InvalidAIExecutionPolicy,
        CloudExportForbidden,
        AIProviderError,
    ):
        app.add_exception_handler(error_type, handle_ai_error)
