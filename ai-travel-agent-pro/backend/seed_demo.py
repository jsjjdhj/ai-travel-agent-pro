"""
一键向 SQLite 写入 3 条预置高保真演示行程（成都 / 京都 / 青岛），
包含完整的 Round 1 -> Round 2 反思日志、v1/v2 版本栈、调研来源与对话记录。
用法：
    cd backend
    python seed_demo.py
"""
from __future__ import annotations

from database import db
from schemas import (
    Accommodation,
    Activity,
    BudgetBreakdown,
    CritiqueReport,
    CritiqueScores,
    DayPlan,
    ItineraryData,
    ResearchSource,
)


def _needs_geo_refresh(trip_id: str) -> bool:
    """历史演示行程若缺少坐标字段，则清理后按最新演示数据重新写入。"""
    detail = db.get_trip(trip_id)
    if detail is None:
        return False
    itineraries = [detail.itinerary] + [v.itinerary for v in detail.versions if v.itinerary is not None]
    for itin in itineraries:
        for day in itin.days:
            for act in day.activities:
                if act.lat is None or act.lng is None:
                    return True
    return False


def seed() -> None:
    # 兼容旧库：仅刷新缺少坐标的预置演示行程，不触碰用户自建行程
    for demo_id in ("demo-chengdu-4d", "demo-kyoto-5d", "demo-qingdao-3d"):
        if _needs_geo_refresh(demo_id):
            db.delete_trip(demo_id)

    existing_ids = {t.id for t in db.list_trips()}

    # 1. 成都 4 日慢节奏美食文化之旅（含 v1 -> v2 版本栈 + Round 1 -> Round 2 反思跃升）
    if "demo-chengdu-4d" not in existing_ids:
        chengdu_v1 = ItineraryData(
            trip_title="成都 4 日慢节奏美食文化之旅",
            destination="成都",
            start_date="2026-12-20",
            num_days=4,
            budget_limit=4000,
            estimated_total_cost=4350,
            cover_image_query="Chengdu Wuhou Shrine red wall bamboo",
            cover_image="/assets/hero-chengdu.png",
            weather_and_tips="12月下旬成都气温约 5~11°C，偏湿冷，建议携带防风保暖外套；三星堆与成都博物馆需提前 3 天在官方公众号实名预约。",
            budget_breakdown=BudgetBreakdown(
                accommodation=1650, dining=1450, tickets_and_activities=650, local_transport=600
            ),
            days=[
                DayPlan(
                    day=1,
                    date="2026-12-20",
                    theme="老城烟火与蜀汉历史",
                    daily_cost=1050,
                    total_distance_km=0.3,
                    activities=[
                        Activity(
                            time_slot="09:30 - 12:00",
                            name="武侯祠博物馆",
                            district="武侯区",
                            lat=30.6450,
                            lng=104.0430,
                            category="culture",
                            estimated_cost=50,
                            transport_tip="地铁3号线高升桥站步行10分钟",
                            description="红墙竹影核心游览区，上午光线柔和适合拍照，避开旅行团高峰。",
                            backup_plan="若遇降雨可延长室内三国历史展馆停留时间",
                            image_query="武侯祠博物馆",
                            image_url="/assets/spot-wuhou.png",
                        ),
                        Activity(
                            time_slot="12:30 - 14:00",
                            name="锦里旁·重辣老火锅",
                            district="武侯区",
                            lat=30.6465,
                            lng=104.0455,
                            category="dining",
                            estimated_cost=320,
                            transport_tip="武侯祠南门步行5分钟",
                            description="初稿误选辛辣锅底，待反思节点纠偏。",
                            backup_plan="可改选清汤鸳鸯锅",
                            image_query="Sichuan cuisine",
                            image_url="/assets/food-sichuan.png",
                        ),
                    ],
                    accommodation=Accommodation(name="春熙路高端设计酒店", area="锦江区", estimated_cost=550),
                ),
                DayPlan(
                    day=2,
                    date="2026-12-21",
                    theme="跨区打卡初稿（待优化）",
                    daily_cost=1200,
                    total_distance_km=59.1,
                    activities=[
                        Activity(
                            time_slot="08:00 - 12:30",
                            name="都江堰景区",
                            district="都江堰市",
                            lat=31.0005,
                            lng=103.6102,
                            category="sightseeing",
                            estimated_cost=180,
                            transport_tip="犀浦站乘城际动车",
                            description="水利工程古迹，但与下午市区行程跨区折返过长。",
                            backup_plan="雨天参观水利博物馆",
                            image_query="Dujiangyan irrigation system",
                            image_url="/assets/cat-culture.png",
                        ),
                        Activity(
                            time_slot="14:30 - 17:30",
                            name="成都大熊猫繁育研究基地",
                            district="成华区",
                            lat=30.7336,
                            lng=104.1456,
                            category="sightseeing",
                            estimated_cost=110,
                            transport_tip="从都江堰返回市区耗时约 1.5 小时",
                            description="下午大熊猫多在午睡，活跃度偏低。",
                            backup_plan="室内熊猫科学探秘馆",
                            image_query="Chengdu Panda Base",
                            image_url="/assets/cat-culture.png",
                        ),
                    ],
                    accommodation=Accommodation(name="春熙路高端设计酒店", area="锦江区", estimated_cost=550),
                ),
                DayPlan(
                    day=3,
                    date="2026-12-22",
                    theme="古蜀文明探索",
                    daily_cost=1100,
                    total_distance_km=0.0,
                    activities=[
                        Activity(
                            time_slot="10:00 - 14:00",
                            name="三星堆博物馆新馆",
                            district="广汉市",
                            lat=30.9932,
                            lng=104.2066,
                            category="culture",
                            estimated_cost=144,
                            transport_tip="成都东站高铁 18 分钟至广汉北站后打车",
                            description="沉浸式观赏青铜神树与黄金面具，建议提前租官方讲解器。",
                            backup_plan="全室内场馆不受天气影响",
                            image_query="Sanxingdui Museum",
                            image_url="/assets/cat-culture.png",
                        ),
                    ],
                    accommodation=Accommodation(name="春熙路高端设计酒店", area="锦江区", estimated_cost=550),
                ),
                DayPlan(
                    day=4,
                    date="2026-12-23",
                    theme="茶馆慢生活与返程",
                    daily_cost=1000,
                    total_distance_km=0.0,
                    activities=[
                        Activity(
                            time_slot="10:00 - 12:30",
                            name="人民公园鹤鸣茶社",
                            district="青羊区",
                            lat=30.6575,
                            lng=104.0545,
                            category="leisure",
                            estimated_cost=80,
                            transport_tip="地铁2号线人民公园站 B 口步行 3 分钟",
                            description="体验百年竹椅盖碗茶，感受地道老成都慢生活。",
                            backup_plan="移步室内茶室包间",
                            image_query="Chengdu teahouse",
                            image_url="/assets/cat-hotel.png",
                        ),
                    ],
                    accommodation=Accommodation(name="返程无住宿", area="双流/天府机场", estimated_cost=0),
                ),
            ],
        )

        chengdu_v2 = ItineraryData(
            trip_title="成都 4 日慢节奏美食文化之旅",
            destination="成都",
            start_date="2026-12-20",
            num_days=4,
            budget_limit=4000,
            estimated_total_cost=3650,
            cover_image_query="Chengdu Wuhou Shrine red wall bamboo",
            cover_image="/assets/hero-chengdu.png",
            weather_and_tips="12月下旬成都气温约 5~11°C，偏湿冷，建议携带防风保暖外套；三星堆与成都博物馆需提前 3 天在官方公众号实名预约。",
            budget_breakdown=BudgetBreakdown(
                accommodation=1350, dining=1100, tickets_and_activities=650, local_transport=550
            ),
            days=[
                DayPlan(
                    day=1,
                    date="2026-12-20",
                    theme="老城烟火与蜀汉历史",
                    daily_cost=920,
                    total_distance_km=2.5,
                    activities=[
                        Activity(
                            time_slot="09:30 - 12:00",
                            name="武侯祠博物馆",
                            district="武侯区",
                            lat=30.6450,
                            lng=104.0430,
                            category="culture",
                            estimated_cost=50,
                            transport_tip="地铁3号线高升桥站步行10分钟",
                            description="红墙竹影核心游览区，上午光线柔和适合拍照，避开旅行团高峰。",
                            backup_plan="若遇降雨可延长室内三国历史展馆停留时间",
                            image_query="武侯祠博物馆",
                            image_url="/assets/spot-wuhou.png",
                        ),
                        Activity(
                            time_slot="12:30 - 14:00",
                            name="锦里旁·清鲜私房川菜",
                            district="武侯区",
                            lat=30.6465,
                            lng=104.0455,
                            category="dining",
                            estimated_cost=160,
                            transport_tip="武侯祠南门步行5分钟",
                            description="主打不辣川菜：开水白菜、甜烧白、松茸炖鸡汤，严格契合不吃辣长期偏好。",
                            backup_plan="周边另有地道菌汤馆可替代",
                            image_query="Sichuan non-spicy cuisine",
                            image_url="/assets/food-sichuan.png",
                        ),
                        Activity(
                            time_slot="15:00 - 17:30",
                            name="杜甫草堂博物馆",
                            district="青羊区",
                            lat=30.6600,
                            lng=104.0290,
                            category="culture",
                            estimated_cost=50,
                            transport_tip="打车约 12 分钟（同属城西文化片区）",
                            description="茅屋故居与梅园幽径相映，冬日人少清幽。",
                            backup_plan="重点游览大雅堂与室内诗史陈列馆",
                            image_query="Du Fu Thatched Cottage",
                            image_url="/assets/cat-culture.png",
                        ),
                    ],
                    accommodation=Accommodation(name="宽窄巷子旁精品禅意酒店", area="青羊区", estimated_cost=450),
                ),
                DayPlan(
                    day=2,
                    date="2026-12-21",
                    theme="城中博物与慢逛茶社",
                    daily_cost=890,
                    total_distance_km=0.9,
                    activities=[
                        Activity(
                            time_slot="09:45 - 12:15",
                            name="成都博物馆",
                            district="青羊区",
                            lat=30.6570,
                            lng=104.0640,
                            category="culture",
                            estimated_cost=0,
                            transport_tip="地铁1/2号线天府广场站西1出口直达",
                            description="系统梳理巴蜀通史与民俗皮影特展，完全室内免受湿冷干扰。",
                            backup_plan="全室内场馆，遇雨无忧",
                            image_query="Chengdu Museum",
                            image_url="/assets/cat-culture.png",
                        ),
                        Activity(
                            time_slot="12:45 - 14:15",
                            name="人民公园旁·老字号赖汤圆与清炖蹄花",
                            district="青羊区",
                            lat=30.6576,
                            lng=104.0550,
                            category="dining",
                            estimated_cost=120,
                            transport_tip="天府广场步行 10 分钟",
                            description="软糯芸豆老妈蹄花配黑芝麻汤圆，温暖清鲜不油腻。",
                            backup_plan="附近宽窄巷子清淡川菜馆",
                            image_query="Chinese soup dumplings",
                            image_url="/assets/food-sichuan.png",
                        ),
                        Activity(
                            time_slot="14:45 - 17:00",
                            name="人民公园鹤鸣茶社",
                            district="青羊区",
                            lat=30.6575,
                            lng=104.0545,
                            category="leisure",
                            estimated_cost=90,
                            transport_tip="餐后步行 5 分钟即达",
                            description="竹椅盖碗茶晒冬日暖阳，悠闲节奏不赶场。",
                            backup_plan="若遇阴雨移步室内复古茶楼",
                            image_query="Chengdu teahouse",
                            image_url="/assets/cat-hotel.png",
                        ),
                    ],
                    accommodation=Accommodation(name="宽窄巷子旁精品禅意酒店", area="青羊区", estimated_cost=450),
                ),
                DayPlan(
                    day=3,
                    date="2026-12-22",
                    theme="古蜀三星堆深度一日",
                    daily_cost=1080,
                    total_distance_km=1.8,
                    activities=[
                        Activity(
                            time_slot="09:30 - 13:30",
                            name="三星堆博物馆新馆",
                            district="广汉市",
                            lat=30.9932,
                            lng=104.2066,
                            category="culture",
                            estimated_cost=144,
                            transport_tip="成都东站高铁 18 分钟至广汉北站后打车 15 分钟",
                            description="沉浸式观赏青铜神树、黄金面具与祭祀坑文物，预留充足慢看时间。",
                            backup_plan="全室内恒温场馆，不受天气影响",
                            image_query="Sanxingdui Museum",
                            image_url="/assets/cat-culture.png",
                        ),
                        Activity(
                            time_slot="14:00 - 15:30",
                            name="广汉金丝面与缠丝兔（清香原味）",
                            district="广汉市",
                            lat=30.9775,
                            lng=104.2025,
                            category="dining",
                            estimated_cost=110,
                            transport_tip="博物馆打车 10 分钟至广汉老街",
                            description="广汉非遗清汤金丝面，细如发丝、鲜美暖胃。",
                            backup_plan="博物馆文创轻食餐厅",
                            image_query="Chinese handmade noodles",
                            image_url="/assets/food-sichuan.png",
                        ),
                    ],
                    accommodation=Accommodation(name="宽窄巷子旁精品禅意酒店", area="青羊区", estimated_cost=450),
                ),
                DayPlan(
                    day=4,
                    date="2026-12-23",
                    theme="金沙遗址与轻松返程",
                    daily_cost=760,
                    total_distance_km=2.4,
                    activities=[
                        Activity(
                            time_slot="09:45 - 12:15",
                            name="金沙遗址博物馆",
                            district="青羊区",
                            lat=30.6815,
                            lng=104.0210,
                            category="culture",
                            estimated_cost=70,
                            transport_tip="地铁7号线金沙博物馆站 C 口直达",
                            description="与昨日三星堆形成古蜀文明闭环，必看太阳神鸟金饰。",
                            backup_plan="全室内陈列馆与遗迹馆",
                            image_query="Jinsha Site Museum",
                            image_url="/assets/cat-culture.png",
                        ),
                        Activity(
                            time_slot="12:45 - 14:15",
                            name="浣花溪旁·川式养生菌汤午宴",
                            district="青羊区",
                            lat=30.6610,
                            lng=104.0270,
                            category="dining",
                            estimated_cost=190,
                            transport_tip="打车 10 分钟",
                            description="告别午宴后取行李轻松前往机场/高铁站。",
                            backup_plan="酒店周边精品粤菜/私房菜",
                            image_query="mushroom chicken soup",
                            image_url="/assets/food-sichuan.png",
                        ),
                    ],
                    accommodation=Accommodation(name="轻松返程", area="机场/高铁站", estimated_cost=0),
                ),
            ],
        )

        chengdu_critiques = [
            CritiqueReport(
                round=1,
                rule_check_passed=False,
                rule_violations=["总预估花费 ¥4,350 超出预算上限 ¥4,000（允许 5% 浮动至 ¥4,200）。"],
                scores=CritiqueScores(
                    route_efficiency=6.5, pacing_balance=7.5, preference_match=7.0, practicality=8.5
                ),
                overall_score=7.4,
                issues=[
                    "Day 2 上午都江堰、下午返回市区熊猫基地，跨区通勤折返超过 2 小时且早起 08:00 违背「不早起(9点后)」记忆。",
                    "Day 1 午餐误选重辣老火锅，与长期饮食记忆「不吃辣」冲突。",
                ],
                revision_instructions="压缩住宿至 ¥450/晚控制总预算至 ¥3,700 以内；将 Day 2 重组为青羊区同片区博物馆+茶社慢逛；替换重辣火锅为清鲜私房川菜。",
                passed=False,
            ),
            CritiqueReport(
                round=2,
                rule_check_passed=True,
                rule_violations=[],
                scores=CritiqueScores(
                    route_efficiency=9.0, pacing_balance=9.2, preference_match=9.5, practicality=8.8
                ),
                overall_score=9.1,
                issues=[],
                revision_instructions="整体地理聚类紧凑、全部活动 09:30 后出发、完全规避辛辣饮食且预算结余 ¥350，高质量通过。",
                passed=True,
            ),
        ]

        chengdu_sources = [
            ResearchSource(title="武侯祠博物馆官方开放时间与预约公告", url="https://www.wuhouci.net.cn/"),
            ResearchSource(title="三星堆博物馆新馆实名购票指南", url="https://www.sxd.cn/"),
            ResearchSource(title="成都博物馆免费预约与常设展介绍", url="https://www.cdmuseum.com/"),
            ResearchSource(title="金沙遗址博物馆参观须知", url="https://www.jinshasitemuseum.com/"),
            ResearchSource(title="成都市气象局 12 月气候特征参考", url="https://www.cma.gov.cn/"),
        ]

        db.create_trip(
            trip_id="demo-chengdu-4d",
            itinerary=chengdu_v1,
            constraints={
                "destination": "成都",
                "start_date": "2026-12-20",
                "num_days": 4,
                "budget_limit": 4000,
                "travelers": "情侣",
                "pace": "悠闲",
                "interests": ["历史博物馆控", "慢节奏美食"],
            },
            research_sources=chengdu_sources,
            critique_logs=[chengdu_critiques[0]],
            initial_change_summary="v1 初稿生成（Round 1 评分 7.4/10，存在超支与跨区折返）",
        )
        db.add_version(
            trip_id="demo-chengdu-4d",
            itinerary=chengdu_v2,
            critique_logs=chengdu_critiques,
            change_summary="v2 反思自纠错终稿（预算 ¥4,350 → ¥3,650，评分 7.4 → 9.1）",
        )
        db.add_chat_message(
            "demo-chengdu-4d",
            "assistant",
            "已为您完成「成都 4 日慢节奏美食文化之旅」的联网调研与双层反思优化！在 Round 1 反思中，系统自动拦截了预算超支（¥4,350 → ¥3,650）和 Day 2 跨区折返问题，并结合您的长期记忆避开了重辣火锅。您可以直接在下方提出任何局部修改意见。",
            related_version=2,
        )

    # 2. 京都 5 日秋枫古韵深度游
    if "demo-kyoto-5d" not in existing_ids:
        kyoto = ItineraryData(
            trip_title="京都 5 日秋枫古韵深度游",
            destination="京都",
            start_date="2026-11-22",
            num_days=5,
            budget_limit=8500,
            estimated_total_cost=7920,
            cover_image_query="Kyoto autumn pagoda maple leaves",
            cover_image="/assets/hero-kyoto.png",
            weather_and_tips="11月下旬京都正值红叶见顷，气温 7~16°C 昼夜温差大；永观堂夜枫与琉璃光院需提前在线预约。",
            budget_breakdown=BudgetBreakdown(
                accommodation=3600, dining=2100, tickets_and_activities=1120, local_transport=1100
            ),
            days=[
                DayPlan(
                    day=1,
                    date="2026-11-22",
                    theme="东山古道与红叶禅意",
                    daily_cost=1650,
                    total_distance_km=0.4,
                    activities=[
                        Activity(
                            time_slot="09:30 - 12:00",
                            name="南禅寺与永观堂",
                            district="左京区",
                            lat=35.0116,
                            lng=135.7936,
                            category="culture",
                            estimated_cost=90,
                            transport_tip="地铁东西线蹴上站步行 10 分钟",
                            description="京都红叶天花板区域，三门登高俯瞰枫海。",
                            backup_plan="重点参观水路阁与方丈室内回廊",
                            image_query="Nanzen-ji Kyoto",
                            image_url="/assets/cat-culture.png",
                        ),
                        Activity(
                            time_slot="12:30 - 14:00",
                            name="南禅寺顺正·传统汤豆腐料理",
                            district="左京区",
                            lat=35.0140,
                            lng=135.7910,
                            category="dining",
                            estimated_cost=280,
                            transport_tip="南禅寺参道步行 3 分钟",
                            description="百年庭院清淡京料理，完全契合不吃辣偏好。",
                            backup_plan="哲学之道旁和风茶寮",
                            image_query="Kyoto yudofu",
                            image_url="/assets/food-sichuan.png",
                        ),
                    ],
                    accommodation=Accommodation(name="四条乌丸精品日式酒店", area="中京区", estimated_cost=900),
                ),
            ],
        )
        db.create_trip(
            trip_id="demo-kyoto-5d",
            itinerary=kyoto,
            constraints={"destination": "京都", "start_date": "2026-11-22", "num_days": 5, "budget_limit": 8500, "travelers": "情侣", "pace": "悠闲"},
            research_sources=[ResearchSource(title="京都市观光协会官方红叶情报", url="https://kyoto.travel/")],
            critique_logs=[
                CritiqueReport(
                    round=1,
                    rule_check_passed=True,
                    rule_violations=[],
                    scores=CritiqueScores(route_efficiency=9.0, pacing_balance=8.8, preference_match=9.2, practicality=8.9),
                    overall_score=9.0,
                    issues=[],
                    revision_instructions="路线聚焦左京区与东山片区，预算可控。",
                    passed=True,
                )
            ],
            initial_change_summary="初始生成（终评 9.0/10）",
        )
        db.add_chat_message(
            "demo-kyoto-5d",
            "assistant",
            "已为您生成「京都 5 日秋枫古韵深度游」（预算 ¥7,920 / ¥8,500），随时可以针对某一天进行局部调整。",
            related_version=1,
        )

    # 3. 青岛 3 日海风轻旅行
    if "demo-qingdao-3d" not in existing_ids:
        qingdao = ItineraryData(
            trip_title="青岛 3 日海风轻旅行",
            destination="青岛",
            start_date="2026-05-15",
            num_days=3,
            budget_limit=2800,
            estimated_total_cost=2480,
            cover_image_query="Qingdao red tile villas sea coast",
            cover_image="/assets/hero-qingdao.png",
            weather_and_tips="5月中旬青岛海风舒适、气温 16~23°C，早晚海边略凉建议备轻薄防风衣。",
            budget_breakdown=BudgetBreakdown(
                accommodation=960, dining=780, tickets_and_activities=360, local_transport=380
            ),
            days=[
                DayPlan(
                    day=1,
                    date="2026-05-15",
                    theme="八大关老建筑与海岸线",
                    daily_cost=860,
                    total_distance_km=0.0,
                    activities=[
                        Activity(
                            time_slot="09:45 - 12:15",
                            name="八大关风景区与花石楼",
                            district="市南区",
                            lat=36.0515,
                            lng=120.3500,
                            category="sightseeing",
                            estimated_cost=20,
                            transport_tip="地铁3号线太平角公园站步行 8 分钟",
                            description="红瓦绿树间的欧式历史别墅群，慢走拍照极佳。",
                            backup_plan="遇雨参观青岛德国总督楼旧址博物馆",
                            image_query="Badaguan Qingdao",
                            image_url="/assets/cat-culture.png",
                        ),
                    ],
                    accommodation=Accommodation(name="五四广场海景精品酒店", area="市南区", estimated_cost=480),
                ),
            ],
        )
        db.create_trip(
            trip_id="demo-qingdao-3d",
            itinerary=qingdao,
            constraints={"destination": "青岛", "start_date": "2026-05-15", "num_days": 3, "budget_limit": 2800, "travelers": "朋友", "pace": "悠闲"},
            research_sources=[ResearchSource(title="青岛市文化和旅游局攻略", url="https://wlj.qingdao.gov.cn/")],
            critique_logs=[
                CritiqueReport(
                    round=1,
                    rule_check_passed=True,
                    rule_violations=[],
                    scores=CritiqueScores(route_efficiency=8.9, pacing_balance=9.0, preference_match=8.8, practicality=8.7),
                    overall_score=8.9,
                    issues=[],
                    revision_instructions="海岸线片区顺路，预算充裕。",
                    passed=True,
                )
            ],
            initial_change_summary="初始生成（终评 8.9/10）",
        )

    print(f"Seed complete! Current trips in SQLite: {len(db.list_trips())}")


if __name__ == "__main__":
    seed()
