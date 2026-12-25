"""One small boundary around OpenAI. No model receives a database tool."""

from django.conf import settings
from openai import OpenAI
from openai.lib._parsing._responses import type_to_text_format_param
from pydantic import BaseModel, ConfigDict

from . import demo_budget


def strict_fields(schema):
    # Local parsers can use defaults. Strict API schemas require every property.
    for field in schema.get("properties", {}).values():
        field.pop("default", None)


class Schema(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, json_schema_extra=strict_fields)


def provider(client):
    # Demo retries need a fresh reservation, including after a timeout.
    return OpenAI(
        api_key=settings.OPENAI_CHAT_API_KEY, timeout=60, max_retries=0 if client.demo_until else 1
    )


def parse(schema, instructions, content, *, client, output_limit=2048):
    model = settings.OPENAI_CHAT_MODEL
    messages = [{"role": "system", "content": instructions}, {"role": "user", "content": content}]
    params = dict(model=model, store=False, text_format=schema, input=messages)
    if client.demo_until:
        demo_budget.require(client, model, "gpt-6-luna", demo_budget.chat_cost(1, output_limit))
        api = provider(client).responses
        # Count the identical strict schema, messages, images and PDFs before generation.
        count = api.input_tokens.count(
            model=model, input=messages, text={"format": type_to_text_format_param(schema)}
        )
        response = demo_budget.request(
            client,
            demo_budget.chat_cost(count.input_tokens, output_limit),
            lambda: api.parse(
                **params,
                max_output_tokens=output_limit,
                service_tier="default",
                prompt_cache_options={"mode": "explicit"},
            ),
            lambda usage: demo_budget.chat_cost(usage.input_tokens, usage.output_tokens),
        )
    else:
        response = provider(client).responses.parse(**params)
    result = response.output_parsed
    if result is None:
        raise ValueError("No structured result")
    return result
