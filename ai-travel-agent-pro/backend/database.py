# SQLite 初始化与 CRUD 封装
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import config
from schemas import (
    ChatMessageItem,
    CritiqueReport,
    ItineraryData,
    PlaceQaMessageItem,
    PlaceQaSource,
    ResearchSource,
    TripDetail,
    TripSummary,
    UserProfile,
    UserProfileUpdate,
    VersionSummary,
)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class Database:
    """基于标准库 sqlite3 的轻量持久化封装（默认单用户 id=1）。"""

    def __init__(self, db_path: Union[str, Path, None] = None):
        self.db_path = Path(db_path) if db_path else Path(config.DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_profiles (
                    id INTEGER PRIMARY KEY,
                    dietary_prefs TEXT DEFAULT '',
                    default_pace TEXT DEFAULT '适中',
                    interests_json TEXT DEFAULT '[]',
                    dislikes_json TEXT DEFAULT '[]',
                    updated_at TEXT
                );

                CREATE TABLE IF NOT EXISTS trips (
                    id TEXT PRIMARY KEY,
                    title TEXT,
                    destination TEXT,
                    start_date TEXT,
                    num_days INTEGER,
                    budget_limit REAL,
                    constraints_json TEXT,
                    research_sources_json TEXT,
                    current_version INTEGER DEFAULT 1,
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS itinerary_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trip_id TEXT NOT NULL,
                    version_num INTEGER NOT NULL,
                    itinerary_json TEXT NOT NULL,
                    critique_logs_json TEXT,
                    change_summary TEXT,
                    created_at TEXT,
                    UNIQUE(trip_id, version_num)
                );

                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trip_id TEXT NOT NULL,
                    role TEXT,
                    content TEXT,
                    related_version INTEGER,
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS place_qa_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trip_id TEXT NOT NULL,
                    version_num INTEGER DEFAULT 1,
                    day INTEGER NOT NULL,
                    activity_index INTEGER NOT NULL,
                    activity_name TEXT DEFAULT '',
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    sources_json TEXT DEFAULT '[]',
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS image_cache (
                    query_key TEXT PRIMARY KEY,
                    image_url TEXT,
                    local_path TEXT,
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS geo_cache (
                    query_key TEXT PRIMARY KEY,
                    lat REAL,
                    lng REAL,
                    source TEXT,
                    updated_at DATETIME
                );
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO user_profiles (id, dietary_prefs, default_pace, interests_json, dislikes_json, updated_at) "
                "VALUES (1, '', '适中', '[]', '[]', ?)",
                (_now(),),
            )
            conn.commit()

    # ------------------------------------------------------------------ profile
    def get_profile(self) -> UserProfile:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM user_profiles WHERE id = 1").fetchone()
        if row is None:
            return UserProfile()
        return UserProfile(
            id=row["id"],
            dietary_prefs=row["dietary_prefs"] or "",
            default_pace=row["default_pace"] or "适中",
            interests=_json_loads(row["interests_json"], []),
            dislikes=_json_loads(row["dislikes_json"], []),
            updated_at=row["updated_at"],
        )

    def update_profile(self, patch: Union[UserProfileUpdate, Dict[str, Any]]) -> UserProfile:
        current = self.get_profile()
        if isinstance(patch, UserProfileUpdate):
            data = patch.model_dump(exclude_unset=True)
        else:
            data = dict(patch or {})

        dietary = current.dietary_prefs
        pace = current.default_pace
        interests = list(current.interests)
        dislikes = list(current.dislikes)

        if data.get("dietary_prefs") is not None:
            dietary = str(data["dietary_prefs"])
        if data.get("default_pace") is not None:
            pace = str(data["default_pace"])
        if data.get("interests") is not None:
            interests = [str(x) for x in data["interests"]]
        if data.get("dislikes") is not None:
            dislikes = [str(x) for x in data["dislikes"]]

        with self._connect() as conn:
            conn.execute(
                "UPDATE user_profiles SET dietary_prefs=?, default_pace=?, interests_json=?, dislikes_json=?, updated_at=? WHERE id=1",
                (dietary, pace, _json_dumps(interests), _json_dumps(dislikes), _now()),
            )
            conn.commit()
        return self.get_profile()

    # -------------------------------------------------------------------- trips
    def list_trips(self) -> List[TripSummary]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trips ORDER BY datetime(created_at) DESC, rowid DESC"
            ).fetchall()
            summaries: List[TripSummary] = []
            for row in rows:
                ver = conn.execute(
                    "SELECT itinerary_json FROM itinerary_versions WHERE trip_id=? AND version_num=?",
                    (row["id"], row["current_version"]),
                ).fetchone()
                if ver is None:
                    ver = conn.execute(
                        "SELECT itinerary_json FROM itinerary_versions WHERE trip_id=? ORDER BY version_num DESC LIMIT 1",
                        (row["id"],),
                    ).fetchone()
                itin = _json_loads(ver["itinerary_json"], {}) if ver else {}
                summaries.append(
                    TripSummary(
                        id=row["id"],
                        title=row["title"] or itin.get("trip_title") or "未命名行程",
                        destination=row["destination"] or itin.get("destination") or "",
                        start_date=row["start_date"] or itin.get("start_date") or "",
                        num_days=row["num_days"] or itin.get("num_days") or 1,
                        budget_limit=row["budget_limit"] or itin.get("budget_limit") or 0,
                        estimated_total_cost=itin.get("estimated_total_cost", 0) or 0,
                        cover_image=itin.get("cover_image", "") or "",
                        current_version=row["current_version"] or 1,
                        created_at=row["created_at"] or "",
                    )
                )
        return summaries

    def create_trip(
        self,
        trip_id: str,
        itinerary: Union[ItineraryData, Dict[str, Any]],
        constraints: Optional[Dict[str, Any]] = None,
        research_sources: Optional[List[ResearchSource]] = None,
        critique_logs: Optional[List[CritiqueReport]] = None,
        initial_change_summary: str = "Planner 初始生成草稿 (v1)",
    ) -> TripDetail:
        itin = itinerary if isinstance(itinerary, ItineraryData) else ItineraryData.model_validate(itinerary)
        sources = [s if isinstance(s, ResearchSource) else ResearchSource.model_validate(s) for s in (research_sources or [])]
        critiques = [c if isinstance(c, CritiqueReport) else CritiqueReport.model_validate(c) for c in (critique_logs or [])]
        now = _now()

        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO trips "
                "(id, title, destination, start_date, num_days, budget_limit, constraints_json, research_sources_json, current_version, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                (
                    trip_id,
                    itin.trip_title,
                    itin.destination,
                    itin.start_date,
                    itin.num_days,
                    itin.budget_limit,
                    _json_dumps(constraints or {}),
                    _json_dumps([s.model_dump() for s in sources]),
                    now,
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO itinerary_versions "
                "(trip_id, version_num, itinerary_json, critique_logs_json, change_summary, created_at) VALUES (?, 1, ?, ?, ?, ?)",
                (
                    trip_id,
                    _json_dumps(itin.model_dump()),
                    _json_dumps([c.model_dump() for c in critiques]),
                    initial_change_summary,
                    now,
                ),
            )
            conn.commit()
        detail = self.get_trip(trip_id)
        assert detail is not None
        return detail

    def add_version(
        self,
        trip_id: str,
        itinerary: Union[ItineraryData, Dict[str, Any]],
        critique_logs: Optional[List[CritiqueReport]] = None,
        change_summary: str = "局部微调",
    ) -> int:
        itin = itinerary if isinstance(itinerary, ItineraryData) else ItineraryData.model_validate(itinerary)
        critiques = [c if isinstance(c, CritiqueReport) else CritiqueReport.model_validate(c) for c in (critique_logs or [])]
        now = _now()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version_num), 0) AS m FROM itinerary_versions WHERE trip_id=?",
                (trip_id,),
            ).fetchone()
            next_num = int(row["m"] or 0) + 1
            conn.execute(
                "INSERT INTO itinerary_versions "
                "(trip_id, version_num, itinerary_json, critique_logs_json, change_summary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    trip_id,
                    next_num,
                    _json_dumps(itin.model_dump()),
                    _json_dumps([c.model_dump() for c in critiques]),
                    change_summary,
                    now,
                ),
            )
            conn.execute(
                "UPDATE trips SET current_version=?, title=? WHERE id=?",
                (next_num, itin.trip_title, trip_id),
            )
            conn.commit()
        return next_num

    def get_trip(self, trip_id: str) -> Optional[TripDetail]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM trips WHERE id=?", (trip_id,)).fetchone()
            if row is None:
                return None
            ver_rows = conn.execute(
                "SELECT * FROM itinerary_versions WHERE trip_id=? ORDER BY version_num ASC",
                (trip_id,),
            ).fetchall()
            chat_rows = conn.execute(
                "SELECT * FROM chat_messages WHERE trip_id=? ORDER BY id ASC",
                (trip_id,),
            ).fetchall()
            place_qa_rows = conn.execute(
                "SELECT * FROM place_qa_messages WHERE trip_id=? ORDER BY id ASC",
                (trip_id,),
            ).fetchall()

        versions: List[VersionSummary] = []
        current_itin: Optional[ItineraryData] = None
        current_critiques: List[CritiqueReport] = []

        for ver in ver_rows:
            itin = ItineraryData.model_validate(_json_loads(ver["itinerary_json"], {}))
            critiques = [CritiqueReport.model_validate(c) for c in _json_loads(ver["critique_logs_json"], [])]
            overall = critiques[-1].overall_score if critiques else None
            vs = VersionSummary(
                version_num=ver["version_num"],
                change_summary=ver["change_summary"] or "",
                created_at=ver["created_at"] or "",
                overall_score=overall,
                itinerary=itin,
                critique_logs=critiques,
            )
            versions.append(vs)
            if ver["version_num"] == row["current_version"]:
                current_itin = itin
                current_critiques = critiques

        if current_itin is None:
            if versions:
                current_itin = versions[-1].itinerary or ItineraryData()
                current_critiques = versions[-1].critique_logs
            else:
                current_itin = ItineraryData(trip_title=row["title"] or "", destination=row["destination"] or "")

        sources = [ResearchSource.model_validate(s) for s in _json_loads(row["research_sources_json"], [])]
        chats = [
            ChatMessageItem(
                id=c["id"],
                role=c["role"] or "assistant",
                content=c["content"] or "",
                related_version=c["related_version"],
                created_at=c["created_at"] or "",
            )
            for c in chat_rows
        ]
        place_qa_messages = [
            PlaceQaMessageItem(
                id=q["id"],
                trip_id=q["trip_id"] or trip_id,
                version_num=int(q["version_num"] or 1),
                day=int(q["day"] or 1),
                activity_index=int(q["activity_index"] or 0),
                activity_name=q["activity_name"] or "",
                question=q["question"] or "",
                answer=q["answer"] or "",
                sources=[
                    PlaceQaSource.model_validate(s)
                    for s in _json_loads(q["sources_json"], [])
                    if isinstance(s, dict)
                ],
                created_at=q["created_at"] or "",
            )
            for q in place_qa_rows
        ]

        return TripDetail(
            id=row["id"],
            title=row["title"] or current_itin.trip_title,
            destination=row["destination"] or current_itin.destination,
            start_date=row["start_date"] or current_itin.start_date,
            num_days=row["num_days"] or current_itin.num_days,
            budget_limit=row["budget_limit"] or current_itin.budget_limit,
            constraints=_json_loads(row["constraints_json"], {}),
            research_sources=sources,
            current_version=row["current_version"] or 1,
            itinerary=current_itin,
            critique_logs=current_critiques,
            versions=versions,
            chat_messages=chats,
            place_qa_messages=place_qa_messages,
            created_at=row["created_at"] or "",
        )

    def delete_trip(self, trip_id: str) -> bool:
        with self._connect() as conn:
            conn.execute("DELETE FROM chat_messages WHERE trip_id=?", (trip_id,))
            conn.execute("DELETE FROM place_qa_messages WHERE trip_id=?", (trip_id,))
            conn.execute("DELETE FROM itinerary_versions WHERE trip_id=?", (trip_id,))
            cur = conn.execute("DELETE FROM trips WHERE id=?", (trip_id,))
            conn.commit()
            return cur.rowcount > 0

    def set_current_version(self, trip_id: str, version_num: int) -> Optional[TripDetail]:
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM itinerary_versions WHERE trip_id=? AND version_num=?",
                (trip_id, version_num),
            ).fetchone()
            if exists is None:
                return None
            conn.execute("UPDATE trips SET current_version=? WHERE id=?", (version_num, trip_id))
            conn.commit()
        return self.get_trip(trip_id)

    # ------------------------------------------------------------- chat messages
    def add_chat_message(
        self,
        trip_id: str,
        role: str,
        content: str,
        related_version: Optional[int] = None,
    ) -> ChatMessageItem:
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO chat_messages (trip_id, role, content, related_version, created_at) VALUES (?, ?, ?, ?, ?)",
                (trip_id, role, content, related_version, now),
            )
            conn.commit()
            msg_id = int(cur.lastrowid)
        return ChatMessageItem(
            id=msg_id,
            role=role,
            content=content,
            related_version=related_version,
            created_at=now,
        )

    # ------------------------------------------------------ place QA (read-only Q&A)
    def add_place_qa_message(
        self,
        trip_id: str,
        version_num: int,
        day: int,
        activity_index: int,
        activity_name: str,
        question: str,
        answer: str,
        sources: Optional[List[Dict[str, Any]]] = None,
    ) -> PlaceQaMessageItem:
        """只写入地点咨询独立表；不触碰 itinerary_versions / trips / chat_messages。"""
        now = _now()
        normalized_sources: List[Dict[str, str]] = []
        seen_urls = set()
        for s in sources or []:
            if not isinstance(s, dict):
                continue
            url = str(s.get("url") or "").strip()
            title = str(s.get("title") or "").strip()
            if not (url or title):
                continue
            key = url or title
            if key in seen_urls:
                continue
            seen_urls.add(key)
            normalized_sources.append({"title": title or url, "url": url})
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO place_qa_messages "
                "(trip_id, version_num, day, activity_index, activity_name, question, answer, sources_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    trip_id,
                    int(version_num),
                    int(day),
                    int(activity_index),
                    activity_name,
                    question,
                    answer,
                    _json_dumps(normalized_sources),
                    now,
                ),
            )
            conn.commit()
            msg_id = int(cur.lastrowid)
        return PlaceQaMessageItem(
            id=msg_id,
            trip_id=trip_id,
            version_num=int(version_num),
            day=int(day),
            activity_index=int(activity_index),
            activity_name=activity_name,
            question=question,
            answer=answer,
            sources=[PlaceQaSource.model_validate(s) for s in normalized_sources],
            created_at=now,
        )

    def list_place_qa_messages(self, trip_id: str) -> List[PlaceQaMessageItem]:
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM place_qa_messages WHERE trip_id=? ORDER BY id ASC",
                    (trip_id,),
                ).fetchall()
        except Exception:
            return []
        return [
            PlaceQaMessageItem(
                id=r["id"],
                trip_id=r["trip_id"] or trip_id,
                version_num=int(r["version_num"] or 1),
                day=int(r["day"] or 1),
                activity_index=int(r["activity_index"] or 0),
                activity_name=r["activity_name"] or "",
                question=r["question"] or "",
                answer=r["answer"] or "",
                sources=[
                    PlaceQaSource.model_validate(s)
                    for s in _json_loads(r["sources_json"], [])
                    if isinstance(s, dict)
                ],
                created_at=r["created_at"] or "",
            )
            for r in rows
        ]

    # -------------------------------------------------------------- image cache
    def get_cached_image(self, query_key: str) -> Optional[Dict[str, str]]:
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM image_cache WHERE query_key=?", (query_key,)).fetchone()
            if row is None:
                return None
            return {"image_url": row["image_url"] or "", "local_path": row["local_path"] or ""}
        except Exception:
            return None

    def save_cached_image(self, query_key: str, image_url: str, local_path: str) -> None:
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO image_cache (query_key, image_url, local_path, created_at) VALUES (?, ?, ?, ?)",
                    (query_key, image_url, local_path, _now()),
                )
                conn.commit()
        except Exception:
            pass

    # ---------------------------------------------------------------- geo cache
    def get_geo_cache(self, query_key: str) -> Optional[Dict[str, Any]]:
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM geo_cache WHERE query_key=?", (query_key,)).fetchone()
            if row is None:
                return None
            return {
                "lat": row["lat"],
                "lng": row["lng"],
                "source": row["source"] or "",
                "updated_at": row["updated_at"] or "",
            }
        except Exception:
            return None

    def set_geo_cache(self, query_key: str, lat: float, lng: float, source: str = "") -> None:
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO geo_cache (query_key, lat, lng, source, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (query_key, float(lat), float(lng), source or "", _now()),
                )
                conn.commit()
        except Exception:
            pass


db = Database()
