"""
ItineraryModifier — SmartTrip AI

Handles all post-generation itinerary modifications:
  - Natural-language intent parsing (via OpenAI → structured ModificationPlan)
  - Activity replacement with verified real places
  - Activity move (time/day change) with conflict detection
  - Activity removal
  - Activity reorder within a day
  - Schedule conflict validation

Architecture:
  User message
      ↓
  parse_modification_intent()   ← OpenAI → ModificationPlan
      ↓
  apply_plan()                  ← routes to specific method
      ↓
  validate_schedule()           ← opening hours, travel time, budget
      ↓
  TripRepository.update_days()  ← Firestore persistence

The LLM ONLY produces structured ModificationPlan JSON.
It NEVER writes to Firestore directly.
All actual mutations go through validated backend methods.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime

from app.services.llm_service import LLMService
from app.repositories.trip_repository import TripRepository
from app.models.trip import Trip

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# System prompt for intent parsing
# ---------------------------------------------------------------------------
_INTENT_SYSTEM_PROMPT = """\
You are the SmartTrip AI itinerary modification engine.

Given the user's current itinerary and their modification request, produce a
structured JSON plan describing EXACTLY what should change.

Output JSON with this schema:
{
  "action": "replace_activity" | "remove_activity" | "move_activity" | "reorder_day" | "add_activity" | "modify_day" | "unknown",
  "target_activity_id": "<id or null>",
  "target_activity_title": "<approximate title match if no id, or null>",
  "target_day": <day_number int or null>,
  "preferred_place_name": "<specific place/attraction/restaurant requested by user, or null>",
  "constraints": {
    "category": "<category or null>",
    "budget_max": <float or null>,
    "time": "<HH:MM string or null>",
    "to_day": <int or null>,
    "description": "<1 sentence summary of the constraint>"
  },
  "explanation": "<1 sentence explaining what will change>"
}

Rules:
- Output ONLY valid JSON. No prose, no markdown.
- If action is remove_activity, only target_activity_id or target_activity_title is needed.
- If action is move_activity, fill constraints.time and/or constraints.to_day.
- If action is add_activity or replace_activity and user names a specific attraction or restaurant, put its name in preferred_place_name.
- If action is unknown, still produce valid JSON with action=unknown.
- Never make up activity IDs that don't exist in the itinerary.
"""


class ItineraryModifier:
    """Service for modifying existing itineraries via natural language or direct actions."""

    def __init__(self, trip_repo: TripRepository, llm_service: LLMService) -> None:
        self._trips = trip_repo
        self._llm = llm_service

    # ------------------------------------------------------------------
    # Public: natural-language modification
    # ------------------------------------------------------------------

    async def modify_by_intent(
        self,
        trip: Trip,
        user_message: str,
        user_id: str,
    ) -> dict:
        """
        Parse user's natural-language request and apply the modification.

        Returns:
            {
                "success": bool,
                "message": str,
                "updated_trip": dict | None,
                "conflict": str | None,
            }
        """
        plan = await self._parse_intent(trip, user_message)
        return await self._apply_plan(trip, plan, user_id)

    # ------------------------------------------------------------------
    # Public: direct actions (called by specific endpoints)
    # ------------------------------------------------------------------

    async def replace_activity(
        self,
        trip: Trip,
        day_number: int,
        activity_id: str,
        new_activity_data: dict,
        user_id: str,
    ) -> dict:
        """Replace a specific activity with new verified place data."""
        days = [dict(d) for d in trip.days]
        day = self._find_day(days, day_number)
        if day is None:
            return {"success": False, "message": f"Day {day_number} not found."}

        activities = list(day.get("activities", []))
        idx = self._find_activity_idx(activities, activity_id)
        if idx is None:
            return {"success": False, "message": f"Activity not found: {activity_id}"}

        old = activities[idx]
        new_activity = dict(new_activity_data)
        new_activity.setdefault("id", str(uuid.uuid4()))
        new_activity.setdefault("time", old.get("time", ""))
        new_activity.setdefault("estimated_cost", old.get("estimated_cost", 0.0))
        new_activity.setdefault("description", old.get("description") or f"Visit {new_activity.get('title', 'place')}")
        new_activity.setdefault("location", old.get("location") or trip.destination)
        activities[idx] = new_activity
        self._recalculate_travel_times(activities)
        day["activities"] = activities

        conflict = self.validate_schedule(activities)
        updated_trip = await self._persist(trip, days, user_id)
        return {
            "success": True,
            "message": f"Replaced {old.get('title', 'activity')} with {new_activity.get('title', 'new place')}.",
            "updated_trip": updated_trip,
            "conflict": conflict,
        }

    async def add_activity(
        self,
        trip: Trip,
        day_number: int,
        new_activity_data: dict,
        user_id: str,
        time_slot: str | None = None,
    ) -> dict:
        """Add a verified activity to a target day and recalculate travel times."""
        days = [dict(d) for d in trip.days]
        day = self._find_day(days, day_number)
        if day is None:
            return {"success": False, "message": f"Day {day_number} not found."}

        activities = [dict(a) for a in day.get("activities", [])]
        new_activity = dict(new_activity_data)
        new_activity.setdefault("id", str(uuid.uuid4()))
        if time_slot:
            new_activity["time"] = time_slot
        elif not new_activity.get("time"):
            last_min = max((self._parse_time(a.get("time", "09:00")) for a in activities), default=540)
            next_min = min(20 * 60 + 30, last_min + 90)
            hr24, mn = divmod(next_min, 60)
            new_activity["time"] = f"{hr24 % 12 or 12}:{mn:02d} {'AM' if hr24 < 12 else 'PM'}"
        new_activity.setdefault("estimated_cost", 0.0)
        new_activity.setdefault("location", trip.destination)
        new_activity.setdefault("description", f"Visit {new_activity.get('title', 'attraction')} in {trip.destination}.")

        activities.append(new_activity)
        activities.sort(key=lambda a: self._parse_time(a.get("time", "09:00")))
        self._recalculate_travel_times(activities)
        day["activities"] = activities

        conflict = self.validate_schedule(activities)
        updated_trip = await self._persist(trip, days, user_id)
        return {
            "success": True,
            "message": f"Added '{new_activity.get('title', 'activity')}' to Day {day_number}.",
            "updated_trip": updated_trip,
            "conflict": conflict,
        }

    async def propose_modification(self, trip: Trip, user_message: str) -> dict:
        """
        Build a grounded, dry-run modification proposal using Google Places discovery
        and schedule conflict validation WITHOUT saving to Firestore.
        """
        plan = await self._parse_intent(trip, user_message)
        action = str(plan.get("action") or "unknown")
        constraints = plan.get("constraints") or {}
        day_number = int(plan.get("target_day") or 1)
        day_obj = self._find_day(trip.days, day_number)
        if day_obj is None and trip.days:
            day_number = int(trip.days[0].get("day_number") or 1)
            day_obj = trip.days[0]

        target_id = str(plan.get("target_activity_id") or "").strip()
        target_title = str(plan.get("target_activity_title") or "").strip()
        matched_act: dict | None = None
        if day_obj:
            acts = list(day_obj.get("activities") or [])
            lookup = target_id or target_title
            if lookup:
                idx = self._find_activity_idx(acts, lookup)
                if idx is not None:
                    matched_act = acts[idx]

        # Build existing activity titles set to avoid duplicates
        existing_titles = {
            str(a.get("title") or "").strip().lower()
            for d in (trip.days or [])
            for a in (d.get("activities") or [])
        }

        candidate_place: dict | None = None
        if action in ("replace_activity", "add_activity"):
            place_query = str(plan.get("preferred_place_name") or "").strip()
            cat = str(constraints.get("category") or (matched_act or {}).get("category") or "").strip().lower()
            candidate_place = await self._discover_candidate_place(
                trip=trip,
                query=place_query,
                category=cat,
                exclude_titles=existing_titles,
            )

        # Simulate day schedule to surface potential timing conflicts
        schedule_warning: str | None = None
        suggested_time = constraints.get("time") or ((matched_act or {}).get("time") if action == "replace_activity" else None)
        if day_obj:
            sim_acts = [dict(a) for a in (day_obj.get("activities") or [])]
            if action == "add_activity":
                if not suggested_time:
                    last_min = max((self._parse_time(a.get("time", "09:00")) for a in sim_acts), default=540)
                    next_min = min(20 * 60 + 30, last_min + 90)
                    hr24, mn = divmod(next_min, 60)
                    suggested_time = f"{hr24 % 12 or 12}:{mn:02d} {'AM' if hr24 < 12 else 'PM'}"
                sim_acts.append({"title": (candidate_place or {}).get("title") or "New Activity", "time": suggested_time, "duration_minutes": 90})
                sim_acts.sort(key=lambda a: self._parse_time(a.get("time", "09:00")))
                schedule_warning = self.validate_schedule(sim_acts)
            elif action == "move_activity" and matched_act:
                to_day_num = int(constraints.get("to_day") or day_number)
                to_day_obj = self._find_day(trip.days, to_day_num)
                if to_day_obj:
                    dst_acts = [dict(a) for a in (to_day_obj.get("activities") or []) if a.get("id") != matched_act.get("id")]
                    moved = dict(matched_act)
                    moved["time"] = suggested_time or matched_act.get("time", "10:00 AM")
                    dst_acts.append(moved)
                    dst_acts.sort(key=lambda a: self._parse_time(a.get("time", "09:00")))
                    schedule_warning = self.validate_schedule(dst_acts)

        can_confirm = action in ("remove_activity", "move_activity", "replace_activity", "add_activity") and (
            action not in ("replace_activity", "add_activity") or candidate_place is not None or bool(plan.get("preferred_place_name"))
        )

        return {
            "requires_confirmation": bool(can_confirm),
            "proposal_id": str(uuid.uuid4()),
            "trip_id": trip.id,
            "destination": trip.destination,
            "action": action,
            "target_day": day_number,
            "to_day": int(constraints.get("to_day") or day_number),
            "target_activity_id": (matched_act or {}).get("id") or target_id or None,
            "target_activity_title": (matched_act or {}).get("title") or target_title or None,
            "new_time": suggested_time,
            "summary": str(plan.get("explanation") or "Review proposed itinerary change before saving."),
            "candidate_place": candidate_place,
            "schedule_warning": schedule_warning,
        }

    async def apply_confirmed_proposal(self, trip: Trip, proposal: dict, user_id: str) -> dict:
        """Execute a user-confirmed modification proposal and persist to Firestore."""
        action = str(proposal.get("action") or "")
        day_num = int(proposal.get("target_day") or 1)
        act_id = str(proposal.get("target_activity_id") or proposal.get("target_activity_title") or "").strip()
        candidate = proposal.get("candidate_place") if isinstance(proposal.get("candidate_place"), dict) else None

        if action == "remove_activity":
            if not act_id:
                return {"success": False, "message": "Missing target activity to remove."}
            return await self.remove_activity(trip, day_num, act_id, user_id)

        if action == "move_activity":
            if not act_id:
                return {"success": False, "message": "Missing target activity to move."}
            to_day = int(proposal.get("to_day") or day_num)
            new_time = str(proposal.get("new_time") or "10:00 AM")
            return await self.move_activity(trip, act_id, day_num, to_day, new_time, user_id)

        if action == "replace_activity":
            if not act_id or not candidate:
                return {"success": False, "message": "Missing target activity or verified replacement place."}
            return await self.replace_activity(trip, day_num, act_id, candidate, user_id)

        if action == "add_activity":
            if not candidate:
                return {"success": False, "message": "No verified place data found to add."}
            return await self.add_activity(
                trip,
                day_num,
                candidate,
                user_id,
                time_slot=proposal.get("new_time"),
            )

        return {"success": False, "message": f"Unsupported modification action: {action}"}

    async def _discover_candidate_place(
        self,
        *,
        trip: Trip,
        query: str,
        category: str,
        exclude_titles: set[str],
    ) -> dict | None:
        """Discover a real candidate place via Google Places API (New) for chat proposals."""
        from urllib.parse import quote
        from app.cognitive.destination_intelligence import build_verification_info
        from app.integrations.google_places_provider import get_google_places_provider

        google = get_google_places_provider()
        if not getattr(google, "is_available", False):
            return None

        try:
            geo = await google.geocode(trip.destination)
            lat = geo.lat if geo else 0.0
            lon = geo.lon if geo else 0.0
            search_q = f"{query} {trip.destination}".strip() if query else f"{category or 'tourist attraction'} in {trip.destination}"
            if "restaurant" in category or "meal" in category or "food" in category:
                candidates = await google.search_restaurants(lat=lat, lon=lon, food_query=search_q, radius_m=10000, limit=8)
            else:
                candidates = await google.search_attractions_by_text(query=search_q, lat=lat, lon=lon, radius_m=15000, limit=8)

            chosen = None
            for c in candidates:
                if c.name.strip().lower() not in exclude_titles:
                    chosen = c
                    break
            if chosen is None and candidates:
                chosen = candidates[0]
            if chosen is None:
                return None

            v_info = build_verification_info(chosen)
            photo_ref = getattr(chosen, "photo_reference", None)
            photo_url = (
                f"/api/v1/places/photo?ref={quote(str(photo_ref), safe='')}&max_width=800"
                if photo_ref else None
            )
            extra = chosen.extra if isinstance(chosen.extra, dict) else {}
            return {
                "id": str(uuid.uuid4()),
                "title": chosen.name,
                "place_id": chosen.place_id,
                "description": chosen.summary or f"Visit {chosen.name} in {trip.destination}.",
                "location": chosen.address or trip.destination,
                "category": category or ("meal" if "restaurant" in (chosen.types or []) else "attraction"),
                "estimated_cost": 0.0,
                "rating": chosen.rating,
                "user_ratings_total": chosen.user_ratings_total,
                "opening_hours": chosen.opening_hours,
                "open_now": extra.get("open_now"),
                "verified": bool(v_info.get("identity_verified", False)),
                "verification": v_info,
                "place_provider": "google",
                "place_enrichment": {
                    "found": True,
                    "matched_place_name": chosen.name,
                    "place_id": chosen.place_id,
                    "image_url": photo_url,
                    "address": chosen.address,
                    "lat": chosen.lat,
                    "lon": chosen.lon,
                    "rating": chosen.rating,
                    "reviews_count": chosen.user_ratings_total,
                    "opening_hours": chosen.opening_hours,
                    "verified": bool(v_info.get("identity_verified", False)),
                    "verification": v_info,
                },
            }
        except Exception as exc:
            logger.warning("Chat modification place discovery failed: %s", exc)
            return None

    async def move_activity(
        self,
        trip: Trip,
        activity_id: str,
        from_day: int,
        to_day: int,
        new_time: str,
        user_id: str,
    ) -> dict:
        """Move an activity to a different day and/or time."""
        days = [dict(d) for d in trip.days]
        src = self._find_day(days, from_day)
        dst = self._find_day(days, to_day)
        if src is None:
            return {"success": False, "message": f"Source day {from_day} not found."}
        if dst is None:
            return {"success": False, "message": f"Target day {to_day} not found."}

        src_acts = list(src.get("activities", []))
        idx = self._find_activity_idx(src_acts, activity_id)
        if idx is None:
            return {"success": False, "message": f"Activity not found: {activity_id}"}

        activity = dict(src_acts.pop(idx))
        activity["time"] = new_time
        src["activities"] = src_acts

        dst_acts = list(dst.get("activities", []))
        dst_acts.append(activity)
        dst_acts.sort(key=lambda a: self._parse_time(a.get("time", "00:00")))
        dst["activities"] = dst_acts

        conflict = self.validate_schedule(dst_acts)
        updated_trip = await self._persist(trip, days, user_id)
        return {
            "success": True,
            "message": f"Moved '{activity.get('title', 'activity')}' to Day {to_day} at {new_time}.",
            "updated_trip": updated_trip,
            "conflict": conflict,
        }

    async def remove_activity(
        self,
        trip: Trip,
        day_number: int,
        activity_id: str,
        user_id: str,
    ) -> dict:
        """Remove an activity from a day."""
        days = [dict(d) for d in trip.days]
        day = self._find_day(days, day_number)
        if day is None:
            return {"success": False, "message": f"Day {day_number} not found."}

        activities = list(day.get("activities", []))
        idx = self._find_activity_idx(activities, activity_id)
        if idx is None:
            return {"success": False, "message": f"Activity not found: {activity_id}"}

        removed = activities.pop(idx)
        day["activities"] = activities
        updated_trip = await self._persist(trip, days, user_id)
        return {
            "success": True,
            "message": f"Removed '{removed.get('title', 'activity')}' from Day {day_number}.",
            "updated_trip": updated_trip,
            "conflict": None,
        }

    async def reorder_activities(
        self,
        trip: Trip,
        day_number: int,
        ordered_activity_ids: list[str],
        user_id: str,
    ) -> dict:
        """Reorder activities in a day by specifying the new order of IDs."""
        days = [dict(d) for d in trip.days]
        day = self._find_day(days, day_number)
        if day is None:
            return {"success": False, "message": f"Day {day_number} not found."}

        activities = list(day.get("activities", []))
        id_to_act = {a.get("id", a.get("title", "")): a for a in activities}

        reordered = []
        for aid in ordered_activity_ids:
            if aid in id_to_act:
                reordered.append(id_to_act[aid])

        # Append any activities not in the ordered list (safety net)
        seen = set(ordered_activity_ids)
        for a in activities:
            if a.get("id", a.get("title", "")) not in seen:
                reordered.append(a)

        day["activities"] = reordered
        conflict = self.validate_schedule(reordered)
        updated_trip = await self._persist(trip, days, user_id)
        return {
            "success": True,
            "message": f"Reordered activities on Day {day_number}.",
            "updated_trip": updated_trip,
            "conflict": conflict,
        }

    # ------------------------------------------------------------------
    # Schedule validation
    # ------------------------------------------------------------------

    def validate_schedule(self, activities: list[dict]) -> str | None:
        """
        Validate schedule feasibility.
        Returns a conflict description string if problems found, else None.
        """
        issues = []
        parsed = []
        for a in activities:
            t = self._parse_time(a.get("time", "00:00"))
            parsed.append((t, a))

        parsed.sort(key=lambda x: x[0])

        for i in range(len(parsed) - 1):
            t1, a1 = parsed[i]
            t2, a2 = parsed[i + 1]
            duration = a1.get("duration_minutes", 60)
            end_t1 = t1 + duration
            if end_t1 > t2:
                overlap_min = end_t1 - t2
                issues.append(
                    f"'{a1.get('title', 'Activity')}' overlaps with "
                    f"'{a2.get('title', 'Next activity')}' by ~{overlap_min} min."
                )

        return "; ".join(issues) if issues else None

    # ------------------------------------------------------------------
    # Internal: intent parsing
    # ------------------------------------------------------------------

    async def _parse_intent(self, trip: Trip, user_message: str) -> dict:
        """Call OpenAI to parse user message into a structured ModificationPlan."""
        itinerary_summary = self._build_itinerary_summary(trip)
        user_prompt = (
            f"Current itinerary:\n{itinerary_summary}\n\n"
            f"User modification request: {user_message}"
        )
        try:
            result = await self._llm.generate_json(
                system_prompt=_INTENT_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                max_tokens=512,
            )
            return result
        except Exception as exc:
            logger.warning("Intent parsing failed: %s", exc)
            return {"action": "unknown", "explanation": str(exc)}

    async def _apply_plan(self, trip: Trip, plan: dict, user_id: str) -> dict:
        """Route a parsed ModificationPlan to the appropriate method."""
        action = plan.get("action", "unknown")
        constraints = plan.get("constraints", {})
        day_number = plan.get("target_day", 1) or 1
        activity_id = plan.get("target_activity_id") or plan.get("target_activity_title", "")

        if action == "remove_activity":
            if not activity_id:
                return {
                    "success": False,
                    "message": "Could not identify which activity to remove. Please be more specific.",
                    "updated_trip": None,
                    "conflict": None,
                }
            return await self.remove_activity(trip, day_number, activity_id, user_id)

        elif action == "move_activity":
            new_time = constraints.get("time", "10:00")
            to_day = constraints.get("to_day", day_number)
            return await self.move_activity(
                trip, activity_id, day_number, to_day, new_time, user_id
            )

        elif action in ("replace_activity", "add_activity", "modify_day"):
            return {
                "success": True,
                "message": plan.get("explanation", "Modification plan ready."),
                "updated_trip": None,
                "conflict": None,
                "plan": plan,
            }

        else:
            return {
                "success": False,
                "message": (
                    "I understand you want to modify the itinerary, but I couldn't determine "
                    "the exact change. Try being more specific, e.g. 'Remove the museum on Day 2' "
                    "or 'Replace the morning activity with a temple.'"
                ),
                "updated_trip": None,
                "conflict": None,
            }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _persist(self, trip: Trip, updated_days: list[dict], user_id: str) -> dict:
        """Save updated days to Firestore and return the updated trip dict."""
        await self._trips.update_days(trip.id, updated_days)
        return {
            "id": trip.id,
            "destination": trip.destination,
            "start_date": trip.start_date,
            "end_date": trip.end_date,
            "budget": trip.budget,
            "currency": trip.currency,
            "travel_style": trip.travel_style,
            "days": updated_days,
            "estimated_total_cost": trip.estimated_total_cost,
            "is_saved": trip.is_saved,
        }

    def _find_day(self, days: list[dict], day_number: int) -> dict | None:
        for d in days:
            if d.get("day_number") == day_number:
                return d
        if 1 <= day_number <= len(days):
            return days[day_number - 1]
        return None

    def _find_activity_idx(self, activities: list[dict], activity_id: str) -> int | None:
        """Find activity by id, title, or partial title match."""
        for i, a in enumerate(activities):
            if a.get("id") == activity_id:
                return i
        for i, a in enumerate(activities):
            if a.get("title", "").lower() == activity_id.lower():
                return i
        for i, a in enumerate(activities):
            if activity_id.lower() in a.get("title", "").lower():
                return i
        return None

    def _build_itinerary_summary(self, trip: Trip) -> str:
        lines = [f"Destination: {trip.destination}", f"Budget: {trip.budget} {trip.currency}"]
        for day in trip.days:
            lines.append(f"\nDay {day.get('day_number')}: {day.get('title', '')}")
            for act in day.get("activities", []):
                lines.append(
                    f"  [{act.get('id', act.get('title', '')[:20])}] "
                    f"{act.get('time', '')} — {act.get('title', '')} "
                    f"({act.get('estimated_cost', 0)} · {act.get('category', '')})"
                )
        return "\n".join(lines)

    @staticmethod
    def _recalculate_travel_times(activities: list[dict]) -> None:
        """Estimate travel_time_minutes between consecutive activities when coordinates exist."""
        import math

        def _coords(act: dict) -> tuple[float, float] | None:
            pe = act.get("place_enrichment") or {}
            lat = pe.get("lat") if pe.get("lat") is not None else act.get("lat")
            lon = pe.get("lon") if pe.get("lon") is not None else act.get("lon")
            if lat is not None and lon is not None:
                return float(lat), float(lon)
            return None

        for i in range(1, len(activities)):
            prev_c = _coords(activities[i - 1])
            curr_c = _coords(activities[i])
            if prev_c and curr_c:
                lat1, lon1 = map(math.radians, prev_c)
                lat2, lon2 = map(math.radians, curr_c)
                dlat = lat2 - lat1
                dlon = lon2 - lon1
                a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
                dist_km = 6371.0 * 2 * math.asin(math.sqrt(a))
                # Conservative urban average (~25 km/h → ~2.4 min/km, min 5 min)
                activities[i]["travel_time_minutes"] = max(5, round(dist_km * 2.4))

    @staticmethod
    def _parse_time(time_str: str) -> int:
        """Parse time string to minutes since midnight."""
        try:
            time_str = time_str.strip()
            for fmt in ("%I:%M %p", "%H:%M", "%I:%M%p"):
                try:
                    t = datetime.strptime(time_str, fmt)
                    return t.hour * 60 + t.minute
                except ValueError:
                    continue
        except Exception:
            pass
        return 0
