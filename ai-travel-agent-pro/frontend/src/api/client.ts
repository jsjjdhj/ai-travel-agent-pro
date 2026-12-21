import type {
  CritiqueReport,
  ItineraryData,
  PlaceQuestionRequest,
  PlaceQuestionResponse,
  ResearchSource,
  SuggestedMemory,
  TripDetail,
  TripRequest,
  TripSummary,
  UserProfile,
  UserProfileUpdate,
} from "../types/travel";

export const DEFAULT_API_BASE = "http://127.0.0.1:8000";

export function resolveAssetUrl(path: string, apiBase: string = DEFAULT_API_BASE): string {
  if (!path) return "";
  if (path.startsWith("http://") || path.startsWith("https://") || path.startsWith("data:")) {
    return path;
  }
  const base = apiBase.replace(/\/+$/, "");
  if (path.startsWith("/")) {
    return `${base}${path}`;
  }
  return `${base}/${path.replace(/^\.\//, "")}`;
}

async function consumeSSEStream(
  response: Response,
  onEvent: (eventName: string, data: any) => void
): Promise<void> {
  if (!response.ok || !response.body) {
    throw new Error(`HTTP ${response.status}: ${response.statusText}`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() || "";

    for (const block of blocks) {
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (dataLines.length > 0) {
        const raw = dataLines.join("\n");
        try {
          onEvent(eventName, JSON.parse(raw));
        } catch {
          onEvent(eventName, { raw });
        }
      }
    }
  }
}

export class TravelApiClient {
  constructor(
    public baseUrl: string = DEFAULT_API_BASE,
    public apiKey: string = ""
  ) {}

  private headers(): HeadersInit {
    const h: Record<string, string> = { "Content-Type": "application/json" };
    if (this.apiKey.trim()) {
      h["X-DeepSeek-API-Key"] = this.apiKey.trim();
    }
    return h;
  }

  private url(path: string): string {
    return `${this.baseUrl.replace(/\/+$/, "")}${path}`;
  }

  async health(): Promise<boolean> {
    try {
      const res = await fetch(this.url("/api/health"));
      return res.ok;
    } catch {
      return false;
    }
  }

  async getProfile(): Promise<UserProfile> {
    const res = await fetch(this.url("/api/profile"));
    if (!res.ok) throw new Error("获取长期偏好失败");
    return res.json();
  }

  async updateProfile(patch: UserProfileUpdate): Promise<UserProfile> {
    const res = await fetch(this.url("/api/profile"), {
      method: "PUT",
      headers: this.headers(),
      body: JSON.stringify(patch),
    });
    if (!res.ok) throw new Error("更新长期偏好失败");
    return res.json();
  }

  async listTrips(): Promise<TripSummary[]> {
    const res = await fetch(this.url("/api/trips"));
    if (!res.ok) throw new Error("获取历史行程失败");
    return res.json();
  }

  async getTrip(tripId: string): Promise<TripDetail> {
    const res = await fetch(this.url(`/api/trips/${tripId}`));
    if (!res.ok) throw new Error("获取行程详情失败");
    return res.json();
  }

  async deleteTrip(tripId: string): Promise<void> {
    const res = await fetch(this.url(`/api/trips/${tripId}`), { method: "DELETE" });
    if (!res.ok) throw new Error("删除行程失败");
  }

  async rollbackVersion(
    tripId: string,
    versionNum: number
  ): Promise<{ trip_id: string; current_version: number; itinerary: ItineraryData }> {
    const res = await fetch(this.url(`/api/trips/${tripId}/rollback/${versionNum}`), {
      method: "POST",
    });
    if (!res.ok) throw new Error("版本回退失败");
    return res.json();
  }

  exportUrl(tripId: string, format: "ics" | "md"): string {
    return this.url(`/api/trips/${tripId}/export?format=${format}`);
  }

  async generateTripStream(
    req: TripRequest,
    handlers: {
      onStep?: (step: string, message: string) => void;
      onSources?: (sources: ResearchSource[]) => void;
      onDraft?: (itinerary: ItineraryData) => void;
      onCritique?: (report: CritiqueReport) => void;
      onFinal?: (payload: { trip_id: string; version_num: number; trip: TripDetail }) => void;
      onError?: (message: string) => void;
    }
  ): Promise<void> {
    const res = await fetch(this.url("/api/trips/generate"), {
      method: "POST",
      headers: this.headers(),
      body: JSON.stringify(req),
    });
    await consumeSSEStream(res, (event, data) => {
      if (event === "step") handlers.onStep?.(data.step, data.message);
      else if (event === "sources") handlers.onSources?.(data.sources || []);
      else if (event === "draft") handlers.onDraft?.(data.itinerary);
      else if (event === "critique") handlers.onCritique?.(data.report);
      else if (event === "final") handlers.onFinal?.(data);
      else if (event === "error") handlers.onError?.(data.message || "未知错误");
    });
  }

  async refineTripStream(
    tripId: string,
    message: string,
    handlers: {
      onStep?: (step: string, msg: string) => void;
      onFinal?: (payload: {
        trip_id: string;
        version_num: number;
        is_itinerary_change: boolean;
        change_summary: string;
        assistant_reply: string;
        itinerary: ItineraryData;
        suggested_memories: SuggestedMemory[];
      }) => void;
      onError?: (message: string) => void;
    }
  ): Promise<void> {
    const res = await fetch(this.url(`/api/trips/${tripId}/refine`), {
      method: "POST",
      headers: this.headers(),
      body: JSON.stringify({ message }),
    });
    await consumeSSEStream(res, (event, data) => {
      if (event === "step") handlers.onStep?.(data.step, data.message);
      else if (event === "final") handlers.onFinal?.(data);
      else if (event === "error") handlers.onError?.(data.message || "局部微调失败");
    });
  }

  /**
   * 地点细节咨询（只读）：POST /api/trips/{id}/place-qa。
   * 独立于 refineTripStream；返回 itinerary_changed=false，不生成新版本。
   */
  async askPlaceQuestion(
    tripId: string,
    payload: PlaceQuestionRequest
  ): Promise<PlaceQuestionResponse> {
    const res = await fetch(this.url(`/api/trips/${tripId}/place-qa`), {
      method: "POST",
      headers: this.headers(),
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      let detail = "";
      try {
        const body = await res.json();
        detail = typeof body?.detail === "string" ? body.detail : JSON.stringify(body?.detail ?? "");
      } catch {
        // ignore non-JSON error bodies
      }
      throw new Error(detail || `地点咨询失败 (HTTP ${res.status})`);
    }
    return res.json();
  }
}
