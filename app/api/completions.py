"""Chat completion endpoint foundation; generation is not implemented yet."""

from fastapi import APIRouter, HTTPException, status

from app.schemas.completion import ChatCompletionRequest, ChatCompletionResponse

router = APIRouter(prefix="/v1/chat", tags=["chat"])


@router.post("/completions", response_model=ChatCompletionResponse)
async def create_chat_completion(
    request: ChatCompletionRequest,
) -> ChatCompletionResponse:
    """Return 501 until provider execution is implemented; never fabricate output."""
    del request
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Chat completion provider execution is not implemented.",
    )
