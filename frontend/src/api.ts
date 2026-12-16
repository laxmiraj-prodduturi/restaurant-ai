export type Role = "customer" | "chef" | "frontdesk";
export interface User { id: number; username: string; display_name: string; role: Role }
export interface Line { line_id: number; item: string; quantity: number; unit_price: string; status: string; reason?: string; notes?: string }
export interface Order { order_id: number; status: string; customer: string; lines: Line[]; total: string; refund_due?: string; recent_events?: string[] }
export interface ChatResponse { session_id: string; reply: string; blocked: boolean; trace: { agent: string; call: string }[]; order: Order | null; guardrail: string[] }
export interface StockRow { item_id: number; name: string; category: string; stock: number }

const TOKEN_KEY = "rai_token";
export const auth = {
  get token() { return sessionStorage.getItem(TOKEN_KEY); },
  set(token: string) { sessionStorage.setItem(TOKEN_KEY, token); },
  clear() { sessionStorage.removeItem(TOKEN_KEY); },
};

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
  const res = await fetch(path, { ...init, headers });
  if (res.status === 401 && auth.token) { auth.clear(); location.reload(); }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = body.detail;
    throw new Error(typeof d === "string" ? d : Array.isArray(d) ? d.map((e: any) => e.msg).join("; ") : `HTTP ${res.status}`);
  }
  return body as T;
}

const post = <T,>(path: string, data: unknown = {}) => req<T>(path, { method: "POST", body: JSON.stringify(data) });

export const api = {
  login: (username: string, password: string) => post<{ access_token: string; user: User }>("/api/auth/login", { username, password }),
  register: (username: string, password: string, display_name: string) =>
    post<{ access_token: string; user: User }>("/api/auth/register", { username, password, display_name }),
  me: () => req<User>("/api/auth/me"),
  chat: (message: string, session_id: string | null) => post<ChatResponse>("/api/chat", { message, session_id }),
  orders: () => req<Order[]>("/api/orders"),
  inventory: () => req<StockRow[]>("/api/inventory"),
  restock: (id: number, quantity: number) => post(`/api/inventory/${id}/restock`, { quantity }),
  start: (id: number) => post(`/api/kitchen/orders/${id}/start`),
  fulfil: (id: number, unavailable_line_ids: number[], reason: string) => post(`/api/kitchen/orders/${id}/fulfil`, { unavailable_line_ids, reason }),
  complete: (id: number) => post(`/api/orders/${id}/complete`),
  cancel: (id: number, reason = "") => post(`/api/orders/${id}/cancel`, { reason }),
  audit: (id: number) => post<{ passed: boolean; mean: number; summary: string; fact_check: { match: boolean; mismatches: string[] } }>(`/api/orders/${id}/audit`),
};
