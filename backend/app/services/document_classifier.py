import asyncio
import json
import re
from typing import Any

import httpx
from app.services.ai_policy import (
    AIProviderRequestFailed,
    AIProviderUnavailable,
    AIExecutionPolicy,
    effective_content_policy,
    require_cloud_export_allowed,
    resolve_ai_execution_policy,
)

CLASSIFICATION_TIMEOUT_SECONDS = 60.0


class ClassificationRequestError(AIProviderRequestFailed):
    """Stable public failure codes without provider URLs, output, or secrets."""

    def __init__(self, error_code: str):
        self.error_code = error_code
        messages = {
            "model_timeout": "分类模型响应超时，请稍后重试",
            "model_unavailable": "分类模型暂不可用，请检查 AI 服务",
            "invalid_response": "分类模型未返回有效的最终 JSON，请重试",
        }
        super().__init__(messages[error_code])


KEYWORD_RULES = [
    ("01 公司战略", ["战略", "愿景", "使命", "商业模式", "竞争", "swot", "规划", "目标"]),
    ("02 产品中心", ["产品", "白皮书", "需求", "研发", "技术", "架构", "版本", "路线图"]),
    ("03 市场与销售", ["市场", "销售", "客户", "渠道", "转化", "品牌", "用户", "增长"]),
    ("04 财务与融资", ["财务", "融资", "现金流", "预算", "成本", "估值", "收入", "利润"]),
    ("05 法务与合规", ["合同", "法务", "合规", "条款", "协议", "隐私", "授权"]),
    ("06 人力资本", ["组织架构", "招聘", "绩效", "股权激励", "人力", "岗位", "人才"]),
    ("07 团队知识", ["复盘", "手册", "知识", "流程", "最佳实践", "经验", "文化", "会议纪要"]),
]


def _normalize(text: str) -> str:
    return text.lower().strip()


def _heuristic_classify(title: str, content: str, folders: list[dict[str, Any]]) -> dict[str, Any] | None:
    haystack = _normalize(f"{title}\n{content[:4000]}")
    score_map: dict[str, int] = {}

    for folder_name, keywords in KEYWORD_RULES:
        score = 0
        for kw in keywords:
            if kw in haystack:
                score += 1
        if score > 0:
            score_map[folder_name] = score

    if not score_map:
        return None

    best_folder_name = max(score_map, key=score_map.get)
    best_folder = next((f for f in folders if f["name"] == best_folder_name), None)
    if not best_folder:
        return None

    return {
        "folder_id": best_folder["id"],
        "folder_name": best_folder_name,
        "category": best_folder_name.replace("01 ", "").replace("02 ", "").replace("03 ", "").replace("04 ", "").replace("05 ", "").replace("06 ", "").replace("07 ", ""),
        "labels": [best_folder_name.replace("01 ", "").replace("02 ", "").replace("03 ", "").replace("04 ", "").replace("05 ", "").replace("06 ", "").replace("07 ", "")],
        "confidence": min(0.95, 0.55 + score_map[best_folder_name] * 0.08),
        "reason": "keyword-match",
    }


async def classify_document(
    title: str,
    content: str,
    folders: list[dict[str, Any]],
    *,
    execution_policy: AIExecutionPolicy | None = None,
    content_policy: str = "inherit",
) -> dict[str, Any]:
    """Always return an AI-based folder/category suggestion and short summary."""
    policy = execution_policy or resolve_ai_execution_policy(None)
    require_cloud_export_allowed(content_policy, mode=policy)
    candidate_folders = folders
    if policy.mode == "mdos_cloud":
        candidate_folders = [
            folder
            for folder in folders
            if effective_content_policy(
                content_policy,
                folder.get("ai_content_policy", "inherit"),
            ) != "local_only"
        ]
        if folders and not candidate_folders:
            require_cloud_export_allowed("local_only", mode=policy)

    heuristic = _heuristic_classify(title, content, candidate_folders)
    selected_folder_policy = "inherit"
    if heuristic:
        selected_folder = next(
            (
                folder
                for folder in candidate_folders
                if folder.get("id") == heuristic.get("folder_id")
            ),
            None,
        )
        if selected_folder:
            selected_folder_policy = selected_folder.get(
                "ai_content_policy",
                "inherit",
            )
    content_policy = effective_content_policy(
        content_policy,
        selected_folder_policy,
    )
    require_cloud_export_allowed(content_policy, mode=policy)

    if policy.mode == "disabled":
        fallback = heuristic or {"folder_id": candidate_folders[0]["id"] if candidate_folders else None, "folder_name": candidate_folders[0]["name"] if candidate_folders else None, "category": candidate_folders[0]["name"] if candidate_folders else "未分类", "labels": [candidate_folders[0]["name"] if candidate_folders else "未分类"], "confidence": 0.4, "reason": "fallback"}
        return {
            "folder_id": fallback.get("folder_id"),
            "folder_name": fallback.get("folder_name"),
            "category": fallback.get("category", "未分类"),
            "labels": fallback.get("labels", ["未分类"]),
            "confidence": fallback.get("confidence", 0.4),
            "reason": fallback.get("reason", "fallback"),
            "summary": (content or "")[:120],
        }
    if (
        not policy.base_url
        or not policy.model
        or (policy.mode == "mdos_cloud" and not policy.api_key)
    ):
        raise AIProviderUnavailable("AI classification provider is not configured")

    folder_names = [f["name"] for f in candidate_folders]
    if folder_names:
        folder_instruction = f"""你必须从以下目录里为文档选择一个且只能选择一个最合适的目录：
{json.dumps(folder_names, ensure_ascii=False)}"""
        folder_example = '"folder_name": "目录名"'
    else:
        folder_instruction = "当前组织尚未创建目录。不要伪造目录，folder_name 必须返回 null。"
        folder_example = '"folder_name": null'
    prompt = f"""
你是企业知识库文档分类器。

{folder_instruction}

只返回简短的最终 JSON，不要思维过程、解释段落或 Markdown。标签最多3个，reason只写一句分类依据：
{{
  {folder_example},
  "category": "分类标签",
  "labels": ["标签1", "标签2", "标签3"],
  "summary": "用一句话总结该文档内容，不超过60字",
  "confidence": 0.0,
  "reason": "一句话解释"
}}

文档标题：{title}
文档内容（节选）：{content[:5000]}
""".strip()

    payload = {
        "model": policy.model,
        "messages": [
            {"role": "system", "content": "你只输出 JSON，不要输出任何解释文本。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": 4096,
    }
    if policy.mode == "local" and "qwen" in policy.model.lower():
        payload["reasoning_effort"] = "none"
        payload["max_tokens"] = 768

    headers = {"Content-Type": "application/json"}
    if policy.api_key:
        headers["Authorization"] = f"Bearer {policy.api_key}"

    try:
        async with asyncio.timeout(CLASSIFICATION_TIMEOUT_SECONDS):
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(CLASSIFICATION_TIMEOUT_SECONDS, connect=5.0),
                trust_env=policy.mode != "local",
                follow_redirects=False,
            ) as client:
                response = await client.post(f"{policy.base_url}/chat/completions", json=payload, headers=headers)
                response.raise_for_status()
                msg = response.json()["choices"][0]["message"]
                # Only the provider's final answer is eligible for publication.
                # Reasoning fields may contain draft/private chain-of-thought.
                raw = msg.get("content") or ""

        match = re.search(r"\{.*\}", raw, re.S)
        data = json.loads(match.group(0) if match else raw)
        if not isinstance(data, dict):
            raise ClassificationRequestError("invalid_response")
        folder = None
        ai_folder_name = (data.get("folder_name") or "").strip()
        if candidate_folders and ai_folder_name:
            # Try exact match first, then prefix-tolerant (e.g. "团队知识" matches "07 团队知识")
            folder = next(
                (c for c in candidate_folders if c["name"] == ai_folder_name),
                None,
            )
            if not folder:
                folder = next(
                    (
                        c
                        for c in candidate_folders
                        if c["name"].split(" ", 1)[-1] == ai_folder_name
                        or ai_folder_name in c["name"]
                    ),
                    None,
                )
        if ai_folder_name and folder is None:
            raise ClassificationRequestError("invalid_response")
        category = data.get("category") or (folder["name"] if folder else "未分类")
        return {
            "folder_id": folder["id"] if folder else None,
            "folder_name": folder["name"] if folder else None,
            "category": category,
            "labels": data.get("labels") or [category],
            "summary": data.get("summary") or (content[:120] if content else ""),
            "confidence": float(data.get("confidence", 0.65)),
            "reason": data.get("reason", "ai-classification"),
        }
    except ClassificationRequestError:
        raise
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise ClassificationRequestError("model_timeout") from exc
    except httpx.HTTPError as exc:
        raise ClassificationRequestError("model_unavailable") from exc
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        raise ClassificationRequestError("invalid_response") from exc
