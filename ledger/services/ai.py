"""One small boundary around OpenAI. No model receives a database tool."""

from django.conf import settings
from openai import OpenAI
from pydantic import BaseModel, ConfigDict


def strict_fields(schema):
    # Local parsers can use defaults. Strict API schemas require every property.
    for field in schema.get("properties", {}).values():
        field.pop("default", None)


class Schema(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, json_schema_extra=strict_fields)


def provider():
    return OpenAI(api_key=settings.OPENAI_CHAT_API_KEY, timeout=60, max_retries=1)


def parse(schema, instructions, content):
    response = provider().responses.parse(
        model=settings.OPENAI_CHAT_MODEL,
        store=False,
        text_format=schema,
        input=[{"role": "system", "content": instructions}, {"role": "user", "content": content}],
    )
    result = response.output_parsed
    if result is None:
        raise ValueError("No structured result")
    return result
