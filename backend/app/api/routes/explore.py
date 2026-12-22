"""
Explore & AR API Router for SmartTrip AI.

- POST /explore/analyze-landmark : Gemini Vision (requires actual image bytes)
- GET  /explore/landmark-info    : Wikipedia landmark summary
- POST /explore/qa               : Image Q&A via Gemini Vision when image_b64 is supplied;
                                   text Q&A via GroqCloud (GPT-OSS 20B) when text-only.
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, get_llm_service
from app.integrations.gemini_vision_service import GeminiVisionService, get_gemini_vision_service
from app.integrations.geoapify_provider import get_geoapify_provider
from app.integrations.navigation_service import get_navigation_service
from app.integrations.wikipedia_service import WikipediaService, get_wikipedia_service
from app.services.llm_service import LLMService
from app.services.place_enrichment_service import get_place_enrichment_service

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


class TellMeMoreRequest(BaseModel):
    place_name: str = Field(..., min_length=1, max_length=200)
    destination: str = Field(default="", max_length=160)
    location_hint: str = Field(default="", max_length=200)
    category: str = Field(default="", max_length=60)


TELL_ME_MORE_SYSTEM_PROMPT = """You are an engaging, knowledgeable travel guide. \
Using ONLY the verified place details and encyclopedia background provided below, write \
a rich 2-paragraph explanation for a visitor: what makes this place notable, historical or \
cultural context, and practical visiting advice. Clearly never invent opening hours, \
ticket prices, or ratings that were not provided."""


@router.post("/tell-me-more", summary="Retrieve grounded place details plus AI guide commentary")
async def tell_me_more(
    request: TellMeMoreRequest,
    current_user: CurrentUser,
    llm_service: LLMService = Depends(get_llm_service),
    wiki_service: WikipediaService = Depends(get_wikipedia_service),
) -> dict[str, Any]:
    """
    Retrieves verified Google Places / Geoapify details and Wikipedia background
    before generating an AI tour-guide explanation, keeping verified facts
    explicitly separate from AI narrative.
    """
    enrichment_service = get_place_enrichment_service(
        get_navigation_service(),
        get_geoapify_provider(),
    )

    async def _fetch_place() -> dict[str, Any] | None:
        if not (request.destination or request.location_hint):
            return None
        return await asyncio.wait_for(
            enrichment_service.enrich_place(
                request.place_name,
                request.location_hint or request.destination,
                request.destination or request.location_hint,
                category=request.category or None,
            ),
            timeout=4.0,
        )

    async def _fetch_wiki() -> dict[str, Any] | None:
        return await asyncio.wait_for(
            wiki_service.get_landmark_info(request.place_name),
            timeout=3.5,
        )

    place_res, wiki_res = await asyncio.gather(
        _fetch_place(),
        _fetch_wiki(),
        return_exceptions=True,
    )
    verified_place = place_res if isinstance(place_res, dict) else None
    wiki_info = wiki_res if isinstance(wiki_res, dict) else None

    fact_lines = [f"Place: {request.place_name}"]
    if request.destination:
        fact_lines.append(f"Destination: {request.destination}")
    if verified_place:
        if verified_place.get("address"):
            fact_lines.append(f"Address: {verified_place['address']}")
        if verified_place.get("category"):
            fact_lines.append(f"Category: {verified_place['category']}")
        if verified_place.get("rating") is not None:
            fact_lines.append(f"Rating: {verified_place['rating']}")
        if verified_place.get("opening_hours"):
            fact_lines.append(f"Opening hours: {verified_place['opening_hours']}")
        if verified_place.get("wikipedia_summary"):
            fact_lines.append(f"Summary: {verified_place['wikipedia_summary']}")
    if wiki_info and wiki_info.get("summary"):
        fact_lines.append(f"Wikipedia extract: {wiki_info['summary']}")

    ai_narrative = ""
    try:
        ai_narrative = await llm_service.chat(
            system_prompt=TELL_ME_MORE_SYSTEM_PROMPT,
            history=[],
            user_prompt="\n".join(fact_lines),
            max_tokens=700,
        )
    except Exception:
        ai_narrative = (
            (wiki_info or {}).get("summary")
            or (verified_place or {}).get("wikipedia_summary")
            or f"Verified background commentary for {request.place_name} is temporarily unavailable."
        )

    return {
        "place_name": request.place_name,
        "verified_place": verified_place,
        "wikipedia": wiki_info,
        "ai_narrative": ai_narrative,
        "has_verified_data": bool(verified_place or wiki_info),
    }
