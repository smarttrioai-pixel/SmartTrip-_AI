"""
Explore & AR API Router for SmartTrip AI.

- POST /explore/analyze-landmark : Gemini Vision (requires actual image bytes)
- GET  /explore/landmark-info    : Wikipedia landmark summary
- POST /explore/qa               : Image Q&A via Gemini Vision when image_b64 is supplied;
                                   text Q&A via GroqCloud (GPT-OSS 20B) when text-only.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.api.deps import CurrentUser, get_llm_service
from app.integrations.gemini_vision_service import GeminiVisionService, get_gemini_vision_service
from app.integrations.wikipedia_service import WikipediaService, get_wikipedia_service
from app.services.llm_service import LLMService

router = APIRouter(prefix="/explore", tags=["Explore & AR"])


class LandmarkAnalysisRequest(BaseModel):
    prompt_hint: str = ""
    image_b64: str | None = None


class LandmarkQARequest(BaseModel):
    landmark_name: str = ""
    question: str
    image_b64: str | None = None


QA_SYSTEM_PROMPT = """You are a knowledgeable tour guide. Answer the visitor's \
question about the given landmark concisely and accurately, in 2-3 sentences. \
If you don't have reliable information to answer, say so rather than guessing."""


@router.post("/analyze-landmark", summary="Analyze landmark image using Gemini Vision")
async def analyze_landmark(
    request: LandmarkAnalysisRequest,
    current_user: CurrentUser,
    vision_service: GeminiVisionService = Depends(get_gemini_vision_service),
) -> dict[str, Any]:
    if not request.image_b64:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="image_b64 is required for visual landmark recognition",
        )
    try:
        return await vision_service.analyze_landmark_image(
            image_b64=request.image_b64, prompt_hint=request.prompt_hint
        )
    except RuntimeError as exc:
        msg = str(exc)
        code = (
            status.HTTP_400_BAD_REQUEST
            if "invalid image" in msg.lower() or "no image" in msg.lower()
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(status_code=code, detail=msg) from exc


@router.get("/landmark-info", summary="Fetch detailed Wikipedia landmark information")
async def get_landmark_info(
    name: str,
    current_user: CurrentUser,
    wiki_service: WikipediaService = Depends(get_wikipedia_service),
) -> dict[str, Any]:
    result = await wiki_service.get_landmark_info(name)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No Wikipedia info found for '{name}'",
        )
    return result


@router.post("/qa", summary="Ask a question about a landmark or uploaded image")
async def landmark_qa(
    request: LandmarkQARequest,
    current_user: CurrentUser,
    llm_service: LLMService = Depends(get_llm_service),
    vision_service: GeminiVisionService = Depends(get_gemini_vision_service),
) -> dict[str, str]:
    """
    When `image_b64` is provided, routes to Gemini Vision (`answer_image_question`)
    using actual image bytes. Otherwise routes text Q&A to GroqCloud (`GPT-OSS 20B`).
    """
    try:
        if request.image_b64:
            answer = await vision_service.answer_image_question(
                question=request.question,
                image_b64=request.image_b64,
                landmark_name=request.landmark_name,
            )
        else:
            answer = await llm_service.chat(
                system_prompt=QA_SYSTEM_PROMPT,
                history=[],
                user_prompt=f"Landmark: {request.landmark_name}\nQuestion: {request.question}",
                max_tokens=1024,
            )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    return {
        "landmark_name": request.landmark_name,
        "question": request.question,
        "answer": answer,
    }
