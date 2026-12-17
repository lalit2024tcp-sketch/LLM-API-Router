"""Authenticated discovery of the model aliases available to a gateway key."""

from fastapi import APIRouter, Depends

from app.api.auth import require_gateway_api_key
from app.core.yaml_config import load_routing_config
from app.db.models import GatewayAPIKey
from app.schemas.models import ModelListResponse


router = APIRouter(prefix="/v1", tags=["models"])


@router.get("/models", response_model=ModelListResponse)
async def list_models(
    gateway_key: GatewayAPIKey = Depends(require_gateway_api_key),
) -> ModelListResponse:
    """List configured aliases the authenticated key is permitted to use."""
    aliases = load_routing_config().models
    return ModelListResponse(
        data=[
            {"id": alias}
            for alias in aliases
            if alias in gateway_key.permitted_model_aliases
        ]
    )
