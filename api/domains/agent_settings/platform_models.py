"""The platform default model, chosen by Platform Administrators."""

from pydantic import BaseModel, ConfigDict, Field

from api.domains.llm_providers.models import MAX_MODEL_ID_LENGTH, MAX_SLUG_LENGTH, MODEL_ID_PATTERN, SLUG_PATTERN

PLATFORM_DEFAULT_MODEL_PATTERN = f"^litellm/{SLUG_PATTERN.strip('^$')}/{MODEL_ID_PATTERN.strip('^$')}$"


class PlatformDefaultModelOption(BaseModel):
    value: str
    label: str
    connection: str


class PlatformDefaultModelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(
        min_length=1,
        max_length=len("litellm/") + MAX_SLUG_LENGTH + 1 + MAX_MODEL_ID_LENGTH,
        pattern=PLATFORM_DEFAULT_MODEL_PATTERN,
    )
