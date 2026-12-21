export type PaceType = "特种兵" | "适中" | "悠闲";

export interface UserProfile {
  id: number;
  dietary_prefs: string;
  default_pace: PaceType;
  interests: string[];
  dislikes: string[];
  updated_at?: string | null;
}

export interface UserProfileUpdate {
  dietary_prefs?: string;
  default_pace?: PaceType;
  interests?: string[];
  dislikes?: string[];
}

export interface TripRequest {
  destination: string;
  start_date: string; // YYYY-MM-DD
  num_days: number;
  budget_limit: number;
  travelers: string;
  pace: PaceType;
  interests: string[];
  special_notes: string;
}

export interface ResearchSource {
  title: string;
  url: string;
}

export interface Activity {
  time_slot: string;
  name: string;
  district: string;
  category: string;
  estimated_cost: number;
  transport_tip: string;
  description: string;
  backup_plan: string;
  image_query: string;
  image_url: string;
}

export interface Accommodation {
  name: string;
  area: string;
  estimated_cost: number;
}

export interface DayPlan {
  day: number;
  date: string;
  theme: string;
  daily_cost: number;
  activities: Activity[];
  accommodation?: Accommodation | null;
}

export interface BudgetBreakdown {
  accommodation: number;
  dining: number;
  tickets_and_activities: number;
  local_transport: number;
}

export interface ItineraryData {
  trip_title: string;
  destination: string;
  start_date: string;
  num_days: number;
  budget_limit: number;
  estimated_total_cost: number;
  cover_image_query: string;
  cover_image: string;
  weather_and_tips: string;
  budget_breakdown: BudgetBreakdown;
  days: DayPlan[];
}

export interface CritiqueScores {
  route_efficiency: number;
  pacing_balance: number;
  preference_match: number;
  practicality: number;
}

export interface CritiqueReport {
  round: number;
  rule_check_passed: boolean;
  rule_violations: string[];
  scores: CritiqueScores;
  overall_score: number;
  issues: string[];
  revision_instructions: string;
  passed: boolean;
}

export interface SuggestedMemory {
  field: "dietary_prefs" | "default_pace" | "interests" | "dislikes";
  value: string;
  reason: string;
}

export interface TripSummary {
  id: string;
  title: string;
  destination: string;
  start_date: string;
  num_days: number;
  budget_limit: number;
  estimated_total_cost: number;
  cover_image: string;
  current_version: number;
  created_at: string;
}

export interface VersionSummary {
  version_num: number;
  change_summary: string;
  created_at: string;
  overall_score?: number | null;
}

export interface ChatMessageItem {
  id: number;
  role: "user" | "assistant";
  content: string;
  related_version?: number | null;
  created_at: string;
}

/** 地点细节咨询引用到的联网来源（独立于行程调研来源） */
export interface PlaceQaSource {
  title: string;
  url: string;
}

/** 针对某一站地点的只读咨询记录（不携带 related_version） */
export interface PlaceQaMessageItem {
  id: number;
  trip_id: string;
  version_num: number;
  day: number;
  activity_index: number;
  activity_name: string;
  question: string;
  answer: string;
  sources: PlaceQaSource[];
  created_at: string;
}

export interface PlaceQuestionRequest {
  day: number;
  activity_index: number;
  question: string;
  version_num?: number | null;
}

export interface PlaceQuestionResponse {
  trip_id: string;
  version_num: number;
  current_version: number;
  day: number;
  activity_index: number;
  activity_name: string;
  question: string;
  answer: string;
  sources: PlaceQaSource[];
  /** 恒为 false：地点咨询不会修改行程或生成新版本 */
  itinerary_changed: boolean;
  message: PlaceQaMessageItem;
}

export interface TripDetail {
  id: string;
  title: string;
  destination: string;
  start_date: string;
  num_days: number;
  budget_limit: number;
  constraints: Record<string, unknown>;
  research_sources: ResearchSource[];
  current_version: number;
  itinerary: ItineraryData;
  critique_logs: CritiqueReport[];
  versions: VersionSummary[];
  chat_messages: ChatMessageItem[];
  place_qa_messages: PlaceQaMessageItem[];
  created_at: string;
}
