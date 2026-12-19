# 精准时段 ICS 与 Markdown 导出
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import List

from schemas import ItineraryData, TripDetail


def _escape_ics(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def export_ics(itinerary: ItineraryData) -> str:
    """生成带精准时段的 RFC 5545 日历内容（全天事件 DTEND 为次日）。"""
    now_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines: List[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//AI Travel Agent Pro//CN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_ics(itinerary.trip_title)}",
    ]

    for day_obj in itinerary.days:
        ymd = (day_obj.date or "").replace("-", "")
        if not ymd:
            continue
        for idx, act in enumerate(day_obj.activities):
            time_match = re.search(r"(\d{1,2}):(\d{2})\s*[-~至]\s*(\d{1,2}):(\d{2})", act.time_slot or "")
            lines.append("BEGIN:VEVENT")
            lines.append(f"UID:travel-agent-{ymd}-{day_obj.day}-{idx}@aitravelpro")
            lines.append(f"DTSTAMP:{now_stamp}")
            if time_match:
                sh, sm, eh, em = time_match.groups()
                lines.append(f"DTSTART:{ymd}T{int(sh):02d}{sm}00")
                lines.append(f"DTEND:{ymd}T{int(eh):02d}{em}00")
            else:
                try:
                    next_day = (datetime.strptime(day_obj.date, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y%m%d")
                except Exception:
                    next_day = ymd
                lines.append(f"DTSTART;VALUE=DATE:{ymd}")
                lines.append(f"DTEND;VALUE=DATE:{next_day}")
            lines.append(f"SUMMARY:{_escape_ics(f'[Day {day_obj.day}] {act.name}')}")
            lines.append(f"LOCATION:{_escape_ics(f'{itinerary.destination} {act.district}')}")
            description = "\n".join(
                [
                    act.description,
                    f"【时间】{act.time_slot}",
                    f"【片区】{act.district}",
                    f"【花费】预估 ¥{act.estimated_cost}",
                    f"【交通】{act.transport_tip}",
                    f"【雨天备选】{act.backup_plan}",
                ]
            )
            lines.append(f"DESCRIPTION:{_escape_ics(description)}")
            lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)


def export_markdown(trip: TripDetail) -> str:
    itin = trip.itinerary
    bd = itin.budget_breakdown

    md = f"# {itin.trip_title}\n\n"
    md += f"- **目的地**：{itin.destination}\n"
    md += f"- **出发日期**：{itin.start_date}（共 {itin.num_days} 天）\n"
    md += f"- **预算上限 / 预估花费**：¥{itin.budget_limit:,.0f} / ¥{itin.estimated_total_cost:,.0f}\n"
    md += f"- **气候与出行贴士**：{itin.weather_and_tips}\n\n"
    md += "## 预算构成\n\n| 类别 | 预估金额 (RMB) |\n| --- | --- |\n"
    md += f"| 住宿 | ¥{bd.accommodation:,.0f} |\n"
    md += f"| 餐饮 | ¥{bd.dining:,.0f} |\n"
    md += f"| 门票与体验 | ¥{bd.tickets_and_activities:,.0f} |\n"
    md += f"| 当地交通 | ¥{bd.local_transport:,.0f} |\n\n"
    md += "## 逐日行程明细\n\n"

    for day in itin.days:
        md += f"### Day {day.day} ({day.date}) — {day.theme}（当日预估 ¥{day.daily_cost:,.0f}）\n\n"
        for act in day.activities:
            md += f"- **{act.time_slot} {act.name}**（{act.district} · {act.category} · ¥{act.estimated_cost:,.0f}）\n"
            md += f"  - 【说明】{act.description}\n"
            md += f"  - 【交通】{act.transport_tip}\n"
            md += f"  - 【雨天备选】{act.backup_plan}\n"
        if day.accommodation and day.accommodation.name:
            md += f"- **推荐住宿**：{day.accommodation.name}（{day.accommodation.area}，¥{day.accommodation.estimated_cost:,.0f}）\n"
        md += "\n"

    if trip.research_sources:
        md += "## 联网调研来源\n\n"
        for source in trip.research_sources:
            md += f"- [{source.title}]({source.url})\n"
    return md
