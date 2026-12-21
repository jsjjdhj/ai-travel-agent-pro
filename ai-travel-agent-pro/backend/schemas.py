# Pydantic v2 强类型数据模型（ItineraryData、CritiqueReport 等）
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class ResearchSource(BaseModel):
    title: str
    url: str
    category: str = "联网调研"
    domain: str = ""


class Activity(BaseModel):
    time_slot: str = ""
    name: str = ""
    district: str = ""
    category: str = "sightseeing"
    estimated_cost: float = 0
    transport_tip: str = ""
    description: str = ""
    backup_plan: str = ""
    image_query: str = ""
    image_url: str = ""
    lat: Optional[float] = None
    lng: Optional[float] = None


class Accommodation(BaseModel):
    name: str = ""
    area: str = ""
    estimated_cost: float = 0


class DayPlan(BaseModel):
    day: int = 1
    date: str = ""
    theme: str = ""
    daily_cost: float = 0
    total_distance_km: Optional[float] = None
    activities: List[Activity] = Field(default_factory=list)
    accommodation: Optional[Accommodation] = None


class BudgetBreakdown(BaseModel):
    accommodation: float = 0
    dining: float = 0
    tickets_and_activities: float = 0
    local_transport: float = 0


class ItineraryData(BaseModel):
    trip_title: str = ""
    destination: str = ""
    start_date: str = ""
    num_days: int = 1
    budget_limit: float = 0
    estimated_total_cost: float = 0
    cover_image_query: str = ""
    cover_image: str = ""
    weather_and_tips: str = ""
    budget_breakdown: BudgetBreakdown = Field(default_factory=BudgetBreakdown)
    days: List[DayPlan] = Field(default_factory=list)


class CritiqueScores(BaseModel):
    route_efficiency: float = 8.0
    pacing_balance: float = 8.0
    preference_match: float = 8.0
    practicality: float = 8.0


class CritiqueReport(BaseModel):
    round: int = 1
    rule_check_passed: bool = True
    rule_violations: List[str] = Field(default_factory=list)
    scores: CritiqueScores = Field(default_factory=CritiqueScores)
    overall_score: float = 8.0
    issues: List[str] = Field(default_factory=list)
    revision_instructions: str = ""
    passed: bool = True


class SuggestedMemory(BaseModel):
    field: Literal["dietary_prefs", "default_pace", "interests", "dislikes"]
    value: str
    reason: str = ""


class UserProfile(BaseModel):
    id: int = 1
    dietary_prefs: str = ""
    default_pace: str = "适中"
    interests: List[str] = Field(default_factory=list)
    dislikes: List[str] = Field(default_factory=list)
    updated_at: Optional[str] = None


class UserProfileUpdate(BaseModel):
    dietary_prefs: Optional[str] = None
    default_pace: Optional[str] = None
    interests: Optional[List[str]] = None
    dislikes: Optional[List[str]] = None


class TripRequest(BaseModel):
    destination: str
    start_date: str
    num_days: int = Field(default=3, ge=1, le=30)
    budget_limit: float = 3000
    travelers: str = "朋友"
    pace: str = "适中"
    interests: List[str] = Field(default_factory=list)
    special_notes: str = ""


class RefineRequest(BaseModel):
    message: str


class TripSummary(BaseModel):
    id: str
    title: str
    destination: str
    start_date: str
    num_days: int
    budget_limit: float
    estimated_total_cost: float
    cover_image: str = ""
    current_version: int = 1
    created_at: str = ""


class VersionSummary(BaseModel):
    version_num: int
    change_summary: str = ""
    created_at: str = ""
    overall_score: Optional[float] = None
    itinerary: Optional[ItineraryData] = None
    critique_logs: List[CritiqueReport] = Field(default_factory=list)
    modified_activity_keys: List[str] = Field(default_factory=list)


class ChatMessageItem(BaseModel):
    id: int
    role: str
    content: str
    related_version: Optional[int] = None
    created_at: str = ""


class PlaceQaSource(BaseModel):
    """地点问答引用到的联网来源（仅用于展示，不进入行程调研来源列表）。"""

    title: str = ""
    url: str = ""


class PlaceQaMessageItem(BaseModel):
    """地点细节问答记录：独立于行程微调对话，不携带 related_version。"""

    id: int
    trip_id: str = ""
    version_num: int = 1
    day: int = 1
    activity_index: int = 0
    activity_name: str = ""
    question: str
    answer: str
    sources: List[PlaceQaSource] = Field(default_factory=list)
    created_at: str = ""


class PlaceQuestionRequest(BaseModel):
    """针对某一站地点的只读咨询请求。"""

    day: int = Field(ge=1)
    activity_index: int = Field(ge=0)
    question: str = Field(min_length=1, max_length=500)
    version_num: Optional[int] = None

    @field_validator("question")
    @classmethod
    def _question_not_blank(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("问题不能为空")
        return text


class PlaceQuestionResponse(BaseModel):
    """地点咨询响应：显式声明 itinerary_changed=False，便于前端与测试断言。"""

    trip_id: str
    version_num: int
    current_version: int
    day: int
    activity_index: int
    activity_name: str
    question: str
    answer: str
    sources: List[PlaceQaSource] = Field(default_factory=list)
    itinerary_changed: bool = False
    message: PlaceQaMessageItem


class TripDetail(BaseModel):
    id: str
    title: str
    destination: str
    start_date: str
    num_days: int
    budget_limit: float
    constraints: Dict[str, Any] = Field(default_factory=dict)
    research_sources: List[ResearchSource] = Field(default_factory=list)
    current_version: int = 1
    itinerary: ItineraryData
    critique_logs: List[CritiqueReport] = Field(default_factory=list)
    versions: List[VersionSummary] = Field(default_factory=list)
    chat_messages: List[ChatMessageItem] = Field(default_factory=list)
    place_qa_messages: List[PlaceQaMessageItem] = Field(default_factory=list)
    created_at: str = ""


class RollbackResponse(BaseModel):
    trip_id: str
    current_version: int
    itinerary: ItineraryData
