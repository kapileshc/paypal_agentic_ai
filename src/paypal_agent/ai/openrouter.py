"""JSON generation through OpenRouter's Chat Completions API."""
import json

import requests

from paypal_agent.observability.tracing import operation


class OpenRouter:
    def __init__(self, api_key, model):
        self.api_key = api_key
        self.model = model

    def decide(self, instructions, data):
        sampling = {"temperature": 0}
        if self.model == "openai/gpt-5-nano":
            sampling = {"reasoning": {"effort": "minimal", "exclude": True}, "max_tokens": 1600}
        with operation("openrouter.generation") as event:
            event["model"] = self.model
            response = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "messages": [{"role": "system", "content": instructions},
                                 {"role": "user", "content": json.dumps(data)}],
                    "response_format": {"type": "json_object"},
                    "provider": {"require_parameters": True},
                    **sampling,
                },
                timeout=45,
            )
            response.raise_for_status()
            payload = response.json()
            usage = payload.get("usage")
            if usage:
                event.update(input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"))
                if isinstance(usage.get("cost"), (int, float)):
                    event["cost_usd"] = usage["cost"]
            value = json.loads(payload["choices"][0]["message"]["content"])
            if not isinstance(value, dict):
                raise ValueError("Expected a JSON object from OpenRouter.")
            return value
