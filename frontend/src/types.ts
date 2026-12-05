// Mirrors the backend's response schemas. Decimal fields arrive as strings.
export type Money = string;

export interface Role { id: string; name: string; code: string; self_assignable: boolean }

export interface User {
  id: string;
  username: string;
  email: string;
  role: { name: string; code: string };
  is_superuser: boolean;
  email_verified: boolean;
  mfa_enabled: boolean;
}

export interface EventItem {
  id: string;
  name: string;
  description: string;
  location: string;
  venue: string;
  total_tickets: number;
  start_time: string;
  end_time: string;
  timezone: string;
  high_demand: boolean;
  organizer_email: string;
  image_url?: string | null;
  canceled_at?: string | null;
  cancel_reason?: string | null;
}

export interface TicketType {
  id: string;
  name: string;
  description: string;
  price: Money;
  total_tickets: number;
  remaining_tickets: number;
  event_id: string;
}

export interface Promo { id: string; code: string; percent_off: number; max_uses: number; used_count: number; expires_at: string | null }
export interface PromoQuote { code: string; percent_off: number; subtotal: Money; discount: Money; total: Money }

export interface Seat { id: string; label: string; row: number; number: number; available: boolean }
export interface SeatSection { ticket_type_id: string; section: string; seats: Seat[] }

export interface Reservation { id: string; ticket_quantity: number }

export interface MyReservation {
  id: string;
  event_id: string;
  event_name: string;
  event_start_time: string;
  event_timezone: string;
  venue: string;
  location: string;
  ticket_type_name: string;
  ticket_quantity: number;
  unit_price: Money;
  total_price: Money;
  status: "confirmed" | "completed" | "canceled" | string;
  expires_at: string;
  checked_in_at: string | null;
  created_at: string;
  seats: string[];
  received_by_transfer: boolean;
  event_canceled: boolean;
  can_cancel: boolean;
  refundable_until: string | null;
}

export interface CheckoutSummary {
  reservation_id: string;
  event_id: string;
  event_name: string;
  ticket_type: string;
  quantity: number;
  unit_price: Money;
  discount: Money;
  total_price: Money;
  status: string;
  expires_at: string;
}

export interface PaymentConfig { provider: "fake" | "razorpay"; currency: string; razorpay_key_id: string }

export interface RazorpayOrder { reservation_id: string; order_id: string; amount: number; currency: string; key_id: string }

export interface QueueStatus { status: "waiting" | "admitted" | "not_queued"; position: number | null; expires_in: number | null }

export interface Analytics {
  event_id: string;
  revenue: Money;
  attendance: number;
  sell_through_rate: number;
  ticket_types: { ticket_type_id: string; name: string; total_tickets: number; sold: number; sell_through_rate: number; revenue: Money }[];
  daily: { day: string; revenue: Money; cumulative_revenue: Money }[];
}

export interface EventReservation {
  id: string;
  ticket_quantity: number;
  user: { email: string; username: string };
  ticket_type: { name: string; price: Money };
}

export interface CheckIn { reservation_id: string; holder_email: string; ticket_type_name: string; ticket_quantity: number; checked_in_at: string }

export interface Payout { event_id: string; settled_transaction_count: number; total_payout_amount: Money; total_platform_fee: Money }

export interface AuditEvent { id: string; created_at: string; action: string; ip_address: string | null; user_agent: string | null }

export interface Session { id: string; user_agent: string | null; ip_address: string | null; signed_in_at: string; last_active_at: string; current: boolean }
