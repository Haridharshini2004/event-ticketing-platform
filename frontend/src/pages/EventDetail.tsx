import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, ApiError, newIdempotencyKey } from "../api";
import { useAuth } from "../auth";
import { Alert, EventImage, Spinner } from "../components/ui";
import { eventDate, money } from "../format";
import { eventPhoto } from "../eventPhotos";
import { useLoad } from "../hooks";
import SeatMap from "../components/SeatMap";
import { useLiveStock } from "../live";
import type { PromoQuote, QueueStatus } from "../types";

export default function EventDetail() {
  const { id = "" } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();
  const event = useLoad(() => api.event(id), [id]);
  const types = useLoad(() => api.ticketTypes(id), [id]);
  const [selected, setSelected] = useState<string>("");
  const [quantity, setQuantity] = useState(1);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [queue, setQueue] = useState<QueueStatus | null>(null);
  // Same key for retries of this exact selection, so a double click or a
  // network retry can't create two reservations.
  const attemptKey = useRef(newIdempotencyKey());

  useEffect(() => { attemptKey.current = newIdempotencyKey(); }, [selected, quantity]);

  const highDemand = event.data?.high_demand ?? false;

  // High-demand events: check whether we're already queued/admitted, then poll.
  useEffect(() => {
    if (!highDemand || !user) return;
    let stop = false;
    const poll = () => api.queueStatus(id).then((s) => { if (!stop) setQueue(s); }).catch(() => {});
    poll();
    const timer = setInterval(poll, 3000);
    return () => { stop = true; clearInterval(timer); };
  }, [highDemand, user, id]);

  const chosen = types.data?.find((t) => t.id === selected);
  const seatMap = useLoad(() => api.seatMap(id), [id]);
  const section = seatMap.data?.find((s) => s.ticket_type_id === selected);
  // Live availability: counts and seat maps update as others book.
  const live = useLiveStock(id, (update) => {
    types.setData((current) => current?.map((t) =>
      t.id in update.remaining ? { ...t, remaining_tickets: update.remaining[t.id] } : t) ?? current);
    if (update.taken_seats) {
      const taken = new Set(update.taken_seats);
      seatMap.setData((current) => current?.map((sec) => ({
        ...sec, seats: sec.seats.map((seat) => ({ ...seat, available: !taken.has(seat.id) })) })) ?? current);
      // A seat someone else just took can't stay in your selection.
      setPickedSeats((now) => now.filter((seatId) => !taken.has(seatId)));
    }
  });
  const [pickedSeats, setPickedSeats] = useState<string[]>([]);
  useEffect(() => { setPickedSeats([]); }, [selected]);
  const toggleSeat = (seatId: string) =>
    setPickedSeats((now) => (now.includes(seatId) ? now.filter((s) => s !== seatId) : [...now, seatId]));
  const count = section ? pickedSeats.length : quantity;
  const soldOutTypes = (types.data ?? []).filter((t) => t.remaining_tickets === 0);
  const [waitlist, setWaitlist] = useState<Record<string, number>>({});
  useEffect(() => {
    if (!user) return;
    for (const t of soldOutTypes) {
      api.waitlistStatus(id, t.id).then((s) => setWaitlist((w) => ({ ...w, [t.id]: s.position }))).catch(() => {});
    }
  }, [user, id, soldOutTypes.length]);
  async function toggleWaitlist(ticketTypeId: string) {
    if (!user) { navigate("/login", { state: { from: `/events/${id}` } }); return; }
    try {
      if (waitlist[ticketTypeId]) {
        await api.leaveWaitlist(id, ticketTypeId);
        setWaitlist((w) => ({ ...w, [ticketTypeId]: 0 }));
      } else {
        const s = await api.joinWaitlist(id, ticketTypeId);
        setWaitlist((w) => ({ ...w, [ticketTypeId]: s.position }));
      }
    } catch (e) { setError((e as Error).message); }
  }
  const [promoInput, setPromoInput] = useState("");
  const [promo, setPromo] = useState<PromoQuote | null>(null);
  const [promoError, setPromoError] = useState<string | null>(null);
  // A quote is for one selection; re-quote when it changes.
  useEffect(() => { setPromo(null); }, [selected, count]);
  async function applyPromo() {
    if (!chosen || !promoInput.trim() || !count) return;
    if (!user) { navigate("/login", { state: { from: `/events/${id}` } }); return; }
    setPromoError(null);
    try { setPromo(await api.promoQuote(id, promoInput.trim(), chosen.id, count)); }
    catch (e) { setPromo(null); setPromoError((e as Error).message); }
  }

  async function reserve() {
    if (!user) { navigate("/login", { state: { from: `/events/${id}` } }); return; }
    if (!chosen) return;
    setBusy(true);
    setError(null);
    try {
      const reservation = await api.reserve(id, chosen.id, count, attemptKey.current, section ? pickedSeats : undefined, promo?.code);
      navigate(`/checkout/${reservation.id}`);
    } catch (e) {
      setError((e as Error).message);
      if (e instanceof ApiError && e.status === 409) { types.reload(); seatMap.reload(); setPickedSeats([]); } // stock changed
    } finally {
      setBusy(false);
    }
  }

  async function joinQueue() {
    if (!user) { navigate("/login", { state: { from: `/events/${id}` } }); return; }
    try { setQueue(await api.joinQueue(id)); } catch (e) { setError((e as Error).message); }
  }

  if (event.loading) return <Spinner />;
  if (event.error || !event.data) return <Alert>{event.error ?? "Event not found."}</Alert>;
  const e = event.data;
  const mustQueue = highDemand && queue?.status !== "admitted";

  return (
    <div className="detail">
      <div className="detail-cover has-image">
        <EventImage src={eventPhoto(e)} alt="" className="detail-bg" />
        <div className="detail-cover-text">
          {e.high_demand && <span className="badge badge-hot">High demand</span>}
          <h1>{e.name}</h1>
          <p>{eventDate(e.start_time)} ({e.timezone}) · {e.venue}, {e.location}</p>
        </div>
      </div>
      <div className="detail-grid">
        <section>
          <h2>About</h2>
          <p className="prewrap">{e.description}</p>
          <p className="muted">Hosted by {e.organizer_email}</p>
        </section>
        {e.canceled_at ? (
          <aside className="card booking">
            <h2>Event cancelled</h2>
            <Alert kind="error">The organizer cancelled this event{e.cancel_reason ? `: ${e.cancel_reason}` : "."}</Alert>
            <p className="muted small">Everyone who booked is refunded in full automatically.</p>
          </aside>
        ) : (
        <aside className="card booking">
          <h2>Tickets {live && <span className="live-dot" title="Availability updates live">Live</span>}</h2>
          {types.loading && <Spinner />}
          {types.data?.length === 0 && <p className="muted">Tickets aren't on sale yet.</p>}
          <div className="ticket-options">
            {types.data?.map((t) => {
              const soldOut = t.remaining_tickets === 0;
              return (
                <label key={t.id} className={`ticket-option${selected === t.id ? " selected" : ""}${soldOut ? " disabled" : ""}`}>
                  <input type="radio" name="ticket" disabled={soldOut} checked={selected === t.id} onChange={() => { setSelected(t.id); setQuantity(1); }} />
                  <div>
                    <strong>{t.name}</strong>
                    <span className="muted small">{t.description}</span>
                  </div>
                  <div className="right">
                    <strong>{money(t.price)}</strong>
                    <span className={`small ${t.remaining_tickets < 10 ? "warn" : "muted"}`}>{soldOut ? "Sold out" : `${t.remaining_tickets} left`}</span>
                  </div>
                </label>
              );
            })}
          </div>
          {chosen && section && (
            <>
              <SeatMap section={section} selected={pickedSeats} onToggle={toggleSeat} max={10} />
              <div className="qty-row">
                <span>{pickedSeats.length ? `${pickedSeats.length} seat(s): ${section.seats.filter((s) => pickedSeats.includes(s.id)).map((s) => s.label).join(", ")}` : "Pick your seats"}</span>
                <strong className="right">{money(Number(chosen.price) * pickedSeats.length)}</strong>
              </div>
            </>
          )}
          {chosen && !section && (
            <div className="qty-row">
              <label htmlFor="qty">Quantity</label>
              <select id="qty" value={quantity} onChange={(ev) => setQuantity(Number(ev.target.value))}>
                {Array.from({ length: Math.min(10, chosen.remaining_tickets) }, (_, i) => i + 1).map((n) => <option key={n}>{n}</option>)}
              </select>
              <strong className="right">{money(Number(chosen.price) * quantity)}</strong>
            </div>
          )}
          {soldOutTypes.length > 0 && (
            <div className="waitlist">
              {soldOutTypes.map((t) => (
                <div key={t.id} className="waitlist-row">
                  <span className="small">
                    <strong>{t.name}</strong> is sold out.{" "}
                    {waitlist[t.id] ? `You're #${waitlist[t.id]} on the waitlist; we'll email you if tickets come back.` : "Get an email if tickets come back."}
                  </span>
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => toggleWaitlist(t.id)}>
                    {waitlist[t.id] ? "Leave waitlist" : "Join waitlist"}
                  </button>
                </div>
              ))}
            </div>
          )}
          {chosen && count > 0 && (
            <div className="promo-row">
              <input aria-label="Promo code" placeholder="Promo code" value={promoInput} maxLength={30}
                onChange={(e) => { setPromoInput(e.target.value); setPromo(null); setPromoError(null); }}
                onKeyDown={(e) => e.key === "Enter" && applyPromo()} />
              <button type="button" className="btn btn-ghost btn-sm" onClick={applyPromo} disabled={!promoInput.trim()}>Apply</button>
            </div>
          )}
          {promo && <Alert kind="success">{promo.code}: {promo.percent_off}% off, you save {money(promo.discount)}. New total {money(promo.total)}.</Alert>}
          <Alert>{promoError}</Alert>
          <Alert>{error}</Alert>
          {mustQueue ? (
            <div className="queue">
              {queue?.status === "waiting" ? (
                <p>You're in the queue: <strong>#{queue.position}</strong>. This page updates by itself.</p>
              ) : (
                <>
                  <p className="muted small">This event is busy. Join the queue and we'll let you in shortly.</p>
                  <button className="btn btn-primary btn-block" onClick={joinQueue}>Join the queue</button>
                </>
              )}
            </div>
          ) : (
            <button className="btn btn-primary btn-block" disabled={user ? !chosen || busy || count === 0 : false} onClick={reserve}>
              {busy ? "Holding seats…" : user ? "Reserve tickets" : "Log in to book"}
            </button>
          )}
          {highDemand && queue?.status === "admitted" && <p className="muted small center">You're in! Reserve within {Math.ceil((queue.expires_in ?? 0) / 60)} min.</p>}
        </aside>
        )}
      </div>
    </div>
  );
}
