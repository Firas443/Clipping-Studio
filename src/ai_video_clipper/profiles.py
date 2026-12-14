"""Content profiles and selection guidance for transcript analysis."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ContentProfile(StrEnum):
    GENERAL = "general"
    COMEDY = "comedy"
    PODCAST = "podcast"
    INTERVIEW = "interview"
    EDUCATIONAL = "educational"
    DOCUMENTARY = "documentary"
    GAMING = "gaming"
    SPORTS = "sports"
    MOTIVATIONAL = "motivational"


@dataclass(frozen=True, slots=True)
class ProfileGuidance:
    label: str
    selection_focus: str


PROFILE_GUIDANCE: dict[ContentProfile, ProfileGuidance] = {
    ContentProfile.GENERAL: ProfileGuidance(
        "General", "complete, compelling ideas with a clear setup and payoff"
    ),
    ContentProfile.COMEDY: ProfileGuidance(
        "Comedy", "self-contained setups, punchlines, callbacks, and verbal reactions"
    ),
    ContentProfile.PODCAST: ProfileGuidance(
        "Podcast", "strong opinions, surprising insights, concise stories, and useful exchanges"
    ),
    ContentProfile.INTERVIEW: ProfileGuidance(
        "Interview", "questions with complete answers, revealing details, and memorable quotes"
    ),
    ContentProfile.EDUCATIONAL: ProfileGuidance(
        "Educational", "clear explanations, practical takeaways, and understandable mini-lessons"
    ),
    ContentProfile.DOCUMENTARY: ProfileGuidance(
        "Documentary", "important facts, narrative turns, context, and emotionally meaningful accounts"
    ),
    ContentProfile.GAMING: ProfileGuidance(
        "Gaming", "spoken reactions, strategic insights, conflict, and narrated turning points"
    ),
    ContentProfile.SPORTS: ProfileGuidance(
        "Sports", "spoken analysis, decisive moments described in speech, reactions, and clear stakes"
    ),
    ContentProfile.MOTIVATIONAL: ProfileGuidance(
        "Motivational", "memorable advice, emotional peaks, transformation, and actionable encouragement"
    ),
}


def profile_values() -> tuple[str, ...]:
    return tuple(profile.value for profile in ContentProfile)

