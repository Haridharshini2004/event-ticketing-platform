import type {
  Analytics, CheckIn, CheckoutSummary, EventItem, EventReservation, MyReservation,
  AuditEvent, PaymentConfig, Promo, PromoQuote, SeatSection, Payout, QueueStatus, RazorpayOrder, Reservation, Role, Session, TicketType, User,
} from "./types";

const BASE = "/api/v1";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

// The access token lives only in memory: a script injected into the page
// can't lift it from storage, and it expires within minutes. The long-lived
// credential is the refresh cookie, which JavaScript can't read at all.
let accessToken: string | null = null;
export const session = {
  set: (value: string | null) => { accessToken = value; },
  has: () => accessToken !== null,
};

// Lets the auth provider react when the session is truly over.
let onSessionEnded: () => void = () => {};
export const setSessionEndedHandler = (fn: () => void) => { onSessionEnded = fn; };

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

async function failure(res: Response): Promise<ApiError> {
  const data = await res.json().catch(() => null);
  if (res.status === 429) {
    const wait = res.headers.get("Retry-After");
    return new ApiError(429, `${errorMessage(data, "Too many requests.")}${wait ? ` Try again in ${wait}s.` : ""}`);
  }
  return new ApiError(res.status, errorMessage(data, `Request failed (${res.status})`));
}

export interface WebToken { access_token: string; expires_in: number; user: User }
export interface MfaChallenge { mfa_required: true; mfa_token: string }

// One refresh at a time, per tab and across tabs: the server rotates the
// refresh token on every use, so parallel refreshes would race. The Web
// Locks API serializes tabs; the shared promise serializes this tab.
let refreshing: Promise<WebToken | null> | null = null;

async function doRefresh(): Promise<WebToken | null> {
  // Races between tabs and lost responses are absorbed by the server's reuse
  // interval, so one attempt is enough.
  const res = await fetch(`${BASE}/auth/refresh`, { method: "POST", headers: { "X-Requested-With": "fetch" } })
    .catch(() => null);
  if (res?.ok) {
    const data = (await res.json()) as WebToken;
    accessToken = data.access_token;
    return data;
  }
  accessToken = null;
  return null;
}

/** Exchanges the refresh cookie for a new access token; null if signed out. */
export function refreshSession(): Promise<WebToken | null> {
  refreshing ??= (navigator.locks
    ? navigator.locks.request("tf-refresh", doRefresh)
    : doRefresh()
  ).finally(() => { refreshing = null; });
  return refreshing;
}

interface Options { method?: string; body?: unknown; form?: URLSearchParams | FormData; idempotencyKey?: string; raw?: boolean }

async function request<T>(path: string, opts: Options = {}, retried = false): Promise<T> {
  const headers: Record<string, string> = { "X-Requested-With": "fetch" };
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  if (opts.idempotencyKey) headers["Idempotency-Key"] = opts.idempotencyKey;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.body); }

  let res: Response;
  try {
    // "no-cache" still uses the HTTP cache, but always revalidates with the
    // ETag (a cheap 304 when nothing changed), so the app never shows data a
    // few seconds stale, e.g. right after cancelling an event.
    res = await fetch(BASE + path, { method: opts.method ?? "GET", headers, body, cache: "no-cache" });
  } catch {
    throw new ApiError(0, "Can't reach the server. Is the API running?");
  }
  // Access token expired mid-session: refresh silently and retry once. The
  // Idempotency-Key is reused, so a retried booking can't happen twice.
  if (res.status === 401 && accessToken && !retried && !path.startsWith("/auth/")) {
    if (await refreshSession()) return request<T>(path, opts, true);
    onSessionEnded();
  }
  if (!res.ok) throw await failure(res);
  if (opts.raw) return (await res.blob()) as T;
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

/** Every page of a list the UI shows whole; the server caps each page. */
async function requestAll<T>(path: string): Promise<T[]> {
  const limit = 200;
  const all: T[] = [];
  for (;;) {
    const page = await request<T[]>(`${path}?limit=${limit}&offset=${all.length}`);
    all.push(...page);
    if (page.length < limit) return all;
  }
}

export const api = {
  login: (email: string, password: string) =>
    request<WebToken | MfaChallenge>("/auth/login", { method: "POST", body: { email, password } }),
  loginSecondFactor: (mfaToken: string, code: string) =>
    request<WebToken>("/auth/login/2fa", { method: "POST", body: { mfa_token: mfaToken, code } }),
  mfaSetup: () => request<{ secret: string; otpauth_uri: string; qr_png_base64: string }>("/auth/2fa/setup", { method: "POST" }),
  mfaEnable: (code: string) => request<{ recovery_codes: string[] }>("/auth/2fa/enable", { method: "POST", body: { code } }),
  mfaDisable: (code: string) => request<void>("/auth/2fa/disable", { method: "POST", body: { code } }),
  logout: () => request<void>("/auth/logout", { method: "POST" }),
  sessions: () => request<Session[]>("/auth/sessions"),
  exportMyData: () => request<Blob>("/account/users/profile/export", { raw: true }),
  deleteAccount: (password: string) => request<void>("/account/users/profile/delete", { method: "POST", body: { password } }),
  activity: () => request<AuditEvent[]>("/auth/activity"),
  revokeSession: (id: string) => request<void>(`/auth/sessions/${id}`, { method: "DELETE" }),
  verifyEmail: (token: string) => request<void>("/auth/verify-email", { method: "POST", body: { token } }),
  resendVerification: () => request<{ detail: string }>("/auth/verify-email/resend", { method: "POST" }),
  requestPasswordReset: (email: string) =>
    request<{ detail: string }>("/auth/password-reset/request", { method: "POST", body: { email } }),
  resetPassword: (token: string, new_password: string) =>
    request<void>("/auth/password-reset/confirm", { method: "POST", body: { token, new_password } }),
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
  myEvents: () => requestAll<EventItem>("/events/mine"),
  event: (id: string) => request<EventItem>(`/events/${id}`),
  createEvent: (body: Omit<EventItem, "id" | "organizer_email" | "image_url">) =>
    request<EventItem>("/events/", { method: "POST", body }),
  updateEvent: (id: string, body: { timezone: string }) =>
    request<EventItem>(`/events/${id}`, { method: "PATCH", body }),
  uploadEventImage: (eventId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ image_url: string }>(`/events/${eventId}/image`, { method: "PUT", form });
  },
  ticketTypes: (eventId: string) => request<TicketType[]>(`/events/${eventId}/ticket_types`),
  createTicketType: (eventId: string, body: { name: string; description: string; price: string; total_tickets: number }) =>
    request<TicketType>(`/events/${eventId}/ticket_types`, { method: "POST", body }),

  reserve: (eventId: string, ticketTypeId: string, quantity: number, idempotencyKey: string, seatIds?: string[], promoCode?: string) =>
    request<Reservation>(`/events/${eventId}/reservations`, {
      method: "POST", idempotencyKey,
      body: { ticket_type_id: ticketTypeId, ticket_quantity: quantity,
              ...(seatIds?.length ? { seat_ids: seatIds } : {}), ...(promoCode ? { promo_code: promoCode } : {}) },
    }),
  promoQuote: (eventId: string, code: string, ticketTypeId: string, quantity: number) =>
    request<PromoQuote>(`/events/${eventId}/promo_codes/${encodeURIComponent(code)}/quote?ticket_type_id=${ticketTypeId}&quantity=${quantity}`),
  promos: (eventId: string) => requestAll<Promo>(`/events/${eventId}/promo_codes/`),
  createPromo: (eventId: string, body: { code: string; percent_off: number; max_uses: number }) =>
    request<Promo>(`/events/${eventId}/promo_codes/`, { method: "POST", body }),
  joinWaitlist: (eventId: string, ticketTypeId: string) =>
    request<{ waiting: boolean; position: number }>(`/events/${eventId}/ticket_types/${ticketTypeId}/waitlist`, { method: "POST" }),
  leaveWaitlist: (eventId: string, ticketTypeId: string) =>
    request<void>(`/events/${eventId}/ticket_types/${ticketTypeId}/waitlist`, { method: "DELETE" }),
  waitlistStatus: (eventId: string, ticketTypeId: string) =>
    request<{ waiting: boolean; position: number }>(`/events/${eventId}/ticket_types/${ticketTypeId}/waitlist`),
  seatMap: (eventId: string) => request<SeatSection[]>(`/events/${eventId}/seats`),
  createSeatLayout: (eventId: string, ticketTypeId: string, rows: number, seatsPerRow: number) =>
    request<{ seats: number }>(`/events/${eventId}/ticket_types/${ticketTypeId}/seats`, {
      method: "POST", body: { rows, seats_per_row: seatsPerRow } }),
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
  transferBooking: (reservationId: string, email: string) =>
    request<{ detail: string }>(`/reservations/${reservationId}/transfer`, { method: "POST", body: { email } }),
  cancelBooking: (reservationId: string) =>
    request<{ status: string; refunded_amount: string }>(`/reservations/${reservationId}/cancel`, { method: "POST" }),
  cancelEvent: (eventId: string, reason: string) =>
    request<{ detail: string }>(`/events/${eventId}/cancel`, { method: "POST", body: { reason: reason || null } }),
  ticketQr: (reservationId: string) => request<Blob>(`/reservations/${reservationId}/qr`, { raw: true }),

  analytics: (eventId: string) => request<Analytics>(`/events/${eventId}/analytics`),
  eventReservations: (eventId: string) => request<EventReservation[]>(`/events/${eventId}/reservations`),
  checkIn: (eventId: string, code: string) =>
    request<CheckIn>(`/events/${eventId}/checkin`, { method: "POST", body: { code } }),
  payout: (eventId: string) => request<Payout>(`/ledger/events/${eventId}/payouts`, { method: "POST" }),
};

/** One key per user action; reuse it when retrying that same action. */
export const newIdempotencyKey = () => crypto.randomUUID();
