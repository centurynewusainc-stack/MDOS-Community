import httpx
from typing import Optional
from app.config import settings
from app.services.ai_policy import (
    AIProviderError,
    AIProviderRequestFailed,
    AIProviderUnavailable,
    AIExecutionDisabled,
    AIExecutionPolicy,
    require_cloud_export_allowed,
    resolve_ai_execution_policy,
)

CONTEXT_DOC_MAX_CHARS = 3_000


class AIService:
    async def chat(
        self,
        messages: list[dict],
        system_prompt: Optional[str] = None,
        context_docs: Optional[list[dict]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        execution_policy: AIExecutionPolicy | None = None,
        reasoning_effort: str | None = None,
    ) -> dict:
        policy = execution_policy or resolve_ai_execution_policy(None)
        if policy.mode == "disabled":
            raise AIExecutionDisabled("AI 功能已禁用；知识库搜索仍可使用")
        for document in context_docs or []:
            require_cloud_export_allowed(
                document.get("ai_content_policy", "inherit"),
                mode=policy,
            )

        model = policy.model
        base_url = policy.base_url
        api_key = policy.api_key
        if not base_url or not model or (policy.mode == "mdos_cloud" and not api_key):
            raise AIProviderUnavailable("AI provider is not configured")

        system_content = system_prompt or """你是 MDOS AI 助手，一个专业的企业决策支持系统。

你的职责：
1. 帮助企业分析战略、市场、财务等问题
2. 基于企业知识库提供有据可依的建议
3. 输出结构化的分析报告

回答格式要求：
- **结论**：核心观点
- **分析依据**：支撑数据和分析
- **建议行动**：具体可执行的步骤

证据规则：
- 知识库片段会带有 [S1]、[S2] 等不可修改的证据编号。
- 只有确实由某个片段支持的陈述才能在句末引用对应编号，例如“现金流存在压力 [S2]”。
- 不得编造编号、文档标题、数字或事实；资料不足时明确写“现有文档不足以判断”。
- 把“文档中的事实”和“你的推断或建议”明确分开。"""

        if context_docs:
            context_text = "\n\n".join([
                f"[{doc.get('citation_id', '')}] 文档：{doc['title']}；位置：{doc.get('heading', '') or '正文'}；"
                f"行号：{doc.get('line_start') or '?'}-{doc.get('line_end') or '?'}\n"
                f"{doc['content'][:CONTEXT_DOC_MAX_CHARS]}"
                for doc in context_docs
            ])
            system_content += f"\n\n以下是本次允许引用的企业知识库证据：\n{context_text}"

        try:
            return await self._chat_openai_compatible(
                base_url,
                api_key,
                model,
                system_content,
                messages,
                temperature,
                local_transport=policy.mode == "local",
                reasoning_effort=reasoning_effort,
            )
        except AIProviderError:
            raise
        except Exception as exc:
            raise AIProviderRequestFailed(
                f"{policy.mode} chat request failed for model {model}"
            ) from exc

    async def _chat_openai_compatible(
        self, base_url: str, api_key: str | None, model: str, system_content: str, messages: list[dict], temperature: float,
        *, local_transport: bool = False, reasoning_effort: str | None = None,
    ) -> dict:
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system_content}] + messages,
            "temperature": temperature,
            "max_tokens": 16384,
        }
        if reasoning_effort is not None:
            payload["reasoning_effort"] = reasoning_effort
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        async with httpx.AsyncClient(
            timeout=300.0,
            trust_env=not local_transport,
            follow_redirects=False,
        ) as client:
            response = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()

        choice = data["choices"][0]
        message = choice["message"]
        # Thinking models (e.g. Qwen3) put output in 'reasoning' field;
        # prefer 'content' but fall back to 'reasoning' when content is empty.
        content = message.get("content") or (message.get("reasoning") if reasoning_effort is None else "") or ""
        return {
            "content": content,
            "model": data.get("model", model),
            "token_count": data.get("usage", {}).get("total_tokens"),
        }
