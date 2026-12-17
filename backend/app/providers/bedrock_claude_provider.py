import json
import boto3
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, Field

from app.config.settings import Settings


class FollowupQueryPlan(BaseModel):
    queries: list[str] = Field(default_factory=list, max_length=2)


class BedrockClaudeProvider:
    """Amazon Bedrock Claude client for barriered query suggestion and grounded explanation."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._client = None

    def _get_client(self):
        if self._client is None:
            self._client = boto3.client("bedrock-runtime", region_name=self.settings.aws_region)
        return self._client

    def suggest_followup_queries(
        self,
        claimed_name: str | None,
        vpa: str,
        snippet_summaries: list[dict[str, str]],
    ) -> list[str]:
        """Strictly barriered: inspects retrieved snippets ONLY to suggest up to 2 search strings.

        Returns plain query strings; never extracts entities, URLs, or verdicts.
        """
        if not self.settings.enable_llm_query_planner or not snippet_summaries:
            return []

        system_prompt = (
            "You are a search query planner. Based ONLY on the provided search snippets, "
            "propose 0 to 2 concise web search query strings to find official registration, "
            "donate pages, or office-bearer/coordinator records. Do NOT invent answers or extract facts. "
            'Return strict JSON: {"queries": ["..."]}'
        )
        user_content = json.dumps(
            {
                "claimed_name": claimed_name,
                "vpa": vpa,
                "retrieved_snippets": snippet_summaries[:8],
            },
            ensure_ascii=False,
        )
        try:
            raw = self._converse_json(system_prompt=system_prompt, user_text=user_content, max_tokens=200)
            parsed = FollowupQueryPlan.model_validate(raw)
            return [q.strip() for q in parsed.queries if 3 <= len(q.strip()) <= 120][:2]
        except Exception:
            return []

    def generate_grounded_explanation(self, payload: dict) -> dict | None:
        """Generate structured donor explanation strictly from serialized investigation JSON."""
        if not self.settings.enable_bedrock_explainer:
            return None

        system_prompt = (
            "You are an evidence-graph auditor for WinterGuard UPI. Summarize ONLY the provided JSON "
            "into 3 to 5 concise donor bullets and practical next steps.\n"
            "STRICT RULES:\n"
            "1. Every bullet MUST cite one or more exact edge_ids from input_json.graph.edges in cited_edge_ids.\n"
            "2. NEVER invent facts, URLs, registration IDs, or names not present in input_json.\n"
            "3. NEVER describe 'unavailable' or 'missing' checks as clean or as proof of fraud.\n"
            "4. Do NOT claim the organisation is guaranteed safe or definitely fraudulent.\n"
            "5. summary_banner MUST align with input_json.risk.risk_band and coverage_band.\n"
            'Return ONLY valid JSON: {"summary_banner": "...", "bullets": [{"text": "...", "cited_edge_ids": ["e_101"]}], "next_steps": ["..."]}'
        )
        try:
            return self._converse_json(
                system_prompt=system_prompt,
                user_text=json.dumps(payload, ensure_ascii=False),
                max_tokens=700,
            )
        except Exception:
            return None

    def _converse_json(self, system_prompt: str, user_text: str, max_tokens: int) -> dict:
        client = self._get_client()
        try:
            response = client.converse(
                modelId=self.settings.bedrock_model_id,
                system=[{"text": system_prompt}],
                messages=[{"role": "user", "content": [{"text": user_text}]}],
                inferenceConfig={"maxTokens": max_tokens, "temperature": 0.0},
            )
        except (BotoCoreError, ClientError) as exc:
            raise RuntimeError(f"Bedrock invocation failed: {exc}") from exc

        blocks = response.get("output", {}).get("message", {}).get("content", [])
        text = "".join(b.get("text", "") for b in blocks).strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:].strip()
        return json.loads(text)
