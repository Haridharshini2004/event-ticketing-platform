import type {
  Analytics, CheckIn, CheckoutSummary, EventItem, EventReservation, MyReservation,
  PaymentConfig, Payout, QueueStatus, RazorpayOrder, Reservation, Role, TicketType, User,
} from "./types";

const BASE = "/api/v1";
const TOKEN_KEY = "tf_token";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export const token = {
  get: (): string | null => { try { return localStorage.getItem(TOKEN_KEY); } catch { return null; } },
  set: (value: string) => { try { localStorage.setItem(TOKEN_KEY, value); } catch { /* private mode */ } },
  clear: () => { try { localStorage.removeItem(TOKEN_KEY); } catch { /* private mode */ } },
};

// Lets the auth provider log out when the server rejects the token.
let onUnauthorized: () => void = () => {};
export const setUnauthorizedHandler = (fn: () => void) => { onUnauthorized = fn; };

/** FastAPI errors are {detail: string} or, for validation, {detail: [{msg, loc}]}. */
function errorMessage(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown })?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d: { msg?: string; loc?: unknown[] }) => {
      const field = d.loc?.[d.loc.length - 1];
      return field && field !== "body" ? `${field}: ${d.msg}` : d.msg;
    }).join("; ");
  }
  return fallback;
}

interface Options { method?: string; body?: unknown; form?: URLSearchParams | FormData; idempotencyKey?: string; raw?: boolean }

async function request<T>(path: string, opts: Options = {}): Promise<T> {
  const headers: Record<string, string> = {};
  const auth = token.get();
  if (auth) headers.Authorization = `Bearer ${auth}`;
  if (opts.idempotencyKey) headers["Idempotency-Key"] = opts.idempotencyKey;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.body); }

  let res: Response;
  try {
    res = await fetch(BASE + path, { method: opts.method ?? "GET", headers, body });
  } catch {
    throw new ApiError(0, "Can't reach the server. Is the API running?");
  }
  if (res.status === 401 && auth) onUnauthorized();
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    if (res.status === 429) {
      const wait = res.headers.get("Retry-After");
      throw new ApiError(429, `${errorMessage(data, "Too many requests.")}${wait ? ` Try again in ${wait}s.` : ""}`);
    }
    throw new ApiError(res.status, errorMessage(data, `Request failed (${res.status})`));
  }
  if (opts.raw) return (await res.blob()) as T;
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const api = {
  login: (email: string, password: string) =>
    request<{ access_token: string }>("/auth/token", {
      method: "POST", form: new URLSearchParams({ username: email, password }),
    }),
  me: () => request<User>("/account/users/profile"),
  logoutEverywhere: () => request<void>("/auth/logout-all", { method: "POST" }),
  changePassword: (current_password: string, new_password: string) =>
    request<void>("/account/users/profile/password", { method: "POST", body: { current_password, new_password } }),
  roles: () => request<Role[]>("/account/roles/"),
  signup: (body: { username: string; email: string; password: string; confirm_password: string; role_id: string }) =>
    request<User>("/account/users/", { method: "POST", body }),

  events: (params: { limit?: number; offset?: number; q?: string } = {}) => {
    const query = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") query.set(k, String(v));
    const qs = query.toString();
    return request<EventItem[]>(`/events/${qs ? `?${qs}` : ""}`);
  },
  myEvents: () => request<EventItem[]>("/events/mine"),
  event: (id: string) => request<EventItem>(`/events/${id}`),
  createEvent: (body: Omit<EventItem, "id" | "organizer_email" | "image_url">) =>
    request<EventItem>("/events/", { method: "POST", body }),
  uploadEventImage: (eventId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ image_url: string }>(`/events/${eventId}/image`, { method: "PUT", form });
  },
  ticketTypes: (eventId: string) => request<TicketType[]>(`/events/${eventId}/ticket_types`),
  createTicketType: (eventId: string, body: { name: string; description: string; price: string; total_tickets: number }) =>
    request<TicketType>(`/events/${eventId}/ticket_types`, { method: "POST", body }),

  reserve: (eventId: string, ticketTypeId: string, quantity: number, idempotencyKey: string) =>
    request<Reservation>(`/events/${eventId}/reservations`, {
      method: "POST", idempotencyKey, body: { ticket_type_id: ticketTypeId, ticket_quantity: quantity },
    }),
  joinQueue: (eventId: string) => request<QueueStatus>(`/events/${eventId}/queue/join`, { method: "POST" }),
  queueStatus: (eventId: string) => request<QueueStatus>(`/events/${eventId}/queue/status`),

  checkout: (reservationId: string) => request<CheckoutSummary>(`/reservations/${reservationId}/checkout`),
  paymentConfig: () => request<PaymentConfig>("/payments/config"),
  payInstant: (reservationId: string, amount: string, idempotencyKey: string) =>
    request(`/reservations/${reservationId}/payments`, {
      method: "POST", idempotencyKey, body: { payment_method: "card", amount },
    }),
  razorpayOrder: (reservationId: string) =>
    request<RazorpayOrder>(`/reservations/${reservationId}/payments/razorpay/order`, { method: "POST" }),
  razorpayVerify: (reservationId: string, body: Record<string, string>) =>
    request(`/reservations/${reservationId}/payments/razorpay/verify`, { method: "POST", body }),

  myReservations: () => request<MyReservation[]>("/reservations/me"),
  ticketQr: (reservationId: string) => request<Blob>(`/reservations/${reservationId}/qr`, { raw: true }),

  analytics: (eventId: string) => request<Analytics>(`/events/${eventId}/analytics`),
  eventReservations: (eventId: string) => request<EventReservation[]>(`/events/${eventId}/reservations`),
  checkIn: (eventId: string, code: string) =>
    request<CheckIn>(`/events/${eventId}/checkin`, { method: "POST", body: { code } }),
  payout: (eventId: string) => request<Payout>(`/ledger/events/${eventId}/payouts`, { method: "POST" }),
};

/** One key per user action; reuse it when retrying that same action. */
export const newIdempotencyKey = () => crypto.randomUUID();
