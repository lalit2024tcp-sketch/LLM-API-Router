"""OpenAI-compatible model discovery response schemas."""

from typing import Literal

from pydantic import BaseModel


class ModelItem(BaseModel):
    id: str
    object: Literal["model"] = "model"
    # Gateway aliases have no individual creation timestamp; keep this stable.
    created: int = 0
    owned_by: str = "ModelSwitch"


class ModelListResponse(BaseModel):
    object: Literal["list"] = "list"
    data: list[ModelItem]
