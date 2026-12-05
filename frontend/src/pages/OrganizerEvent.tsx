import { useCallback, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { Alert, ConfirmDialog, EventImage, Spinner } from "../components/ui";
import { eventDate, money, percent } from "../format";
import { eventPhoto } from "../eventPhotos";
import { useFlash, useLoad } from "../hooks";
import type { Analytics, CheckIn, TicketType } from "../types";

function RevenueChart({ daily }: { daily: Analytics["daily"] }) {
  if (daily.length === 0) return <p className="muted">No sales yet.</p>;
  const max = Math.max(...daily.map((d) => Number(d.revenue)));
  return (
    <div className="bars" role="img" aria-label="Daily revenue">
      {daily.map((d) => (
        <div key={d.day} className="bar-col" title={`${d.day}: ${money(d.revenue)}`}>
          <div className="bar" style={{ height: `${Math.max(4, (Number(d.revenue) / max) * 100)}%` }} />
          <span className="bar-label">{d.day.slice(5)}</span>
        </div>
      ))}
    </div>
  );
}

export default function OrganizerEvent() {
  const { id = "" } = useParams();
  const created = useFlash<boolean>("created");
  const event = useLoad(() => api.event(id), [id]);
  const types = useLoad(() => api.ticketTypes(id), [id]);
  const analytics = useLoad(() => api.analytics(id), [id]);
  const bookings = useLoad(() => api.eventReservations(id), [id]);

  const [tt, setTt] = useState({ name: "", description: "", price: "", total_tickets: 50 });
  const [ttError, setTtError] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [checkIn, setCheckIn] = useState<{ ok?: CheckIn; error?: string } | null>(null);
  const [payout, setPayout] = useState<string | null>(null);
  const [payoutError, setPayoutError] = useState<string | null>(null);
  const [photo, setPhoto] = useState<string | null>(null);
  const [photoError, setPhotoError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const seatSections = useLoad(() => api.seatMap(id), [id]);
  const promos = useLoad(() => api.promos(id), [id]);
  const [newPromo, setNewPromo] = useState({ code: "", percent: "", uses: "" });
  const [promoError, setPromoError] = useState<string | null>(null);
  const seated = new Set(seatSections.data?.map((s) => s.ticket_type_id));
  const [layoutFor, setLayoutFor] = useState<TicketType | null>(null);
  const closeLayout = useCallback(() => setLayoutFor(null), []);
  const [layout, setLayout] = useState({ rows: "", perRow: "" });
  const [layoutBusy, setLayoutBusy] = useState(false);
  const [layoutError, setLayoutError] = useState<string | null>(null);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const closeConfirm = useCallback(() => setConfirmCancel(false), []);
  const [cancelReason, setCancelReason] = useState("");
  const [cancelBusy, setCancelBusy] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);

  const [zone, setZone] = useState<string | null>(null);
  const [zoneError, setZoneError] = useState<string | null>(null);

  async function saveZone(e: FormEvent) {
    e.preventDefault();
    setZoneError(null);
    try {
      await api.updateEvent(id, { timezone: (zone ?? "").trim() });
      setZone(null);
      event.reload();
    } catch (err) { setZoneError((err as Error).message); }
  }

  async function addPromo(e: FormEvent) {
    e.preventDefault();
    setPromoError(null);
    try {
      await api.createPromo(id, { code: newPromo.code, percent_off: Number(newPromo.percent), max_uses: Number(newPromo.uses) });
      setNewPromo({ code: "", percent: "", uses: "" });
      promos.reload();
    } catch (err) { setPromoError((err as Error).message); }
  }

  async function createLayout() {
    if (!layoutFor) return;
    setLayoutBusy(true);
    setLayoutError(null);
    try {
      await api.createSeatLayout(id, layoutFor.id, Number(layout.rows), Number(layout.perRow));
      setLayoutFor(null);
      seatSections.reload();
    } catch (err) {
      setLayoutError((err as Error).message);
    } finally {
      setLayoutBusy(false);
    }
  }

  async function cancelEvent() {
    setCancelBusy(true);
    setCancelError(null);
    try {
      await api.cancelEvent(id, cancelReason.trim());
      setConfirmCancel(false);
      event.reload();
      bookings.reload();
    } catch (err) {
      setCancelError((err as Error).message);
    } finally {
      setCancelBusy(false);
    }
  }

  async function uploadPhoto(file: File) {
    if (file.size > 5 * 1024 * 1024) { setPhotoError("Image must be 5 MB or smaller."); return; }
    setUploading(true);
    setPhotoError(null);
    try {
      setPhoto((await api.uploadEventImage(id, file)).image_url);
    } catch (err) {
      setPhotoError((err as Error).message);
    } finally {
      setUploading(false);
    }
  }

  async function addTicketType(e: FormEvent) {
    e.preventDefault();
    setTtError(null);
    try {
      await api.createTicketType(id, { ...tt, total_tickets: Number(tt.total_tickets) });
      setTt({ name: "", description: "", price: "", total_tickets: 50 });
      types.reload();
    } catch (err) { setTtError((err as Error).message); }
  }

  async function scan(e: FormEvent) {
    e.preventDefault();
    try {
      setCheckIn({ ok: await api.checkIn(id, code) });
      setCode("");
      bookings.reload();
    } catch (err) { setCheckIn({ error: (err as Error).message }); }
  }

  async function settle() {
    setPayoutError(null);
    try {
      const p = await api.payout(id);
      setPayout(p.settled_transaction_count === 0
        ? "Nothing new to settle."
        : `Settled ${p.settled_transaction_count} payments: ${money(p.total_payout_amount)} to you, ${money(p.total_platform_fee)} platform fee.`);
    } catch (err) { setPayoutError((err as Error).message); }
  }

  if (event.loading) return <Spinner />;
  if (event.error || !event.data) return <Alert>{event.error}</Alert>;
  const a = analytics.data;

  return (
    <>
      <p><Link to="/organizer">← Your events</Link></p>
      <div className="page-head">
        <div>
          <h1>{event.data.name}</h1>
          <p className="muted">{eventDate(event.data.start_time)} ({event.data.timezone}) · {event.data.venue}, {event.data.location}</p>
          {zone === null ? (
            <button className="btn btn-ghost btn-sm" onClick={() => setZone(event.data!.timezone)}>Change time zone</button>
          ) : (
            <form className="form inline-form" onSubmit={saveZone}>
              <input required maxLength={64} aria-label="Venue time zone" placeholder="Asia/Kolkata" value={zone} onChange={(e) => setZone(e.target.value)} />
              <button className="btn btn-primary btn-sm">Save</button>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setZone(null)}>Close</button>
            </form>
          )}
          <Alert>{zoneError}</Alert>
        </div>
        <Link className="btn btn-ghost" to={`/events/${id}`}>View public page</Link>
      </div>
      {created && <Alert kind="success">Event created. Add a ticket type below to start selling.</Alert>}

      <section className="card photo-card">
        <EventImage src={photo ?? eventPhoto(event.data)} alt={`${event.data.name} photo`} className="photo-preview" />
        <div>
          <h2>Event photo</h2>
          <p className="muted small">
            {photo || event.data.image_url
              ? "Shown on the event list and page."
              : "Showing a suggested photo based on your event's name. Upload your own to replace it."}
            {" "}JPEG, PNG or WebP up to 5 MB; it's resized and location data is removed.
          </p>
          <label className="btn btn-ghost">
            {uploading ? "Uploading…" : event.data.image_url || photo ? "Change photo" : "Upload photo"}
            <input type="file" accept="image/jpeg,image/png,image/webp" hidden disabled={uploading} onChange={(ev) => {
              const file = ev.target.files?.[0];
              ev.target.value = "";
              if (file) uploadPhoto(file);
            }} />
          </label>
          <Alert>{photoError}</Alert>
        </div>
      </section>

      <div className="stats">
        <div className="stat card"><span>Revenue</span><strong>{a ? money(a.revenue) : "—"}</strong></div>
        <div className="stat card"><span>Tickets sold</span><strong>{a?.attendance ?? "—"}</strong></div>
        <div className="stat card"><span>Sell-through</span><strong>{a ? percent(a.sell_through_rate) : "—"}</strong></div>
      </div>

      <div className="two-col">
        <section className="card">
          <h2>Daily revenue</h2>
          {a ? <RevenueChart daily={a.daily} /> : <Alert>{analytics.error}</Alert>}
          <div className="payout">
            <button className="btn btn-ghost" onClick={settle}>Settle payout</button>
            <span className="muted small">Moves paid sales to your account, minus a 5% fee. Safe to click twice.</span>
          </div>
          {payout && <Alert kind="success">{payout}</Alert>}
          <Alert>{payoutError}</Alert>
        </section>

        <section className="card">
          <h2>Check in at the door</h2>
          <form onSubmit={scan} className="form">
            <label>Ticket code
              <input required placeholder="TKT1.… (from a QR scanner)" value={code} onChange={(e) => setCode(e.target.value)} />
            </label>
            <button className="btn btn-primary">Check in</button>
          </form>
          {checkIn?.ok && <Alert kind="success">Admitted {checkIn.ok.ticket_quantity} × {checkIn.ok.ticket_type_name} for {checkIn.ok.holder_email}</Alert>}
          {checkIn?.error && <Alert>{checkIn.error}</Alert>}
        </section>
      </div>

      <section className="card">
        <h2>Ticket types</h2>
        <table className="table">
          <thead><tr><th>Name</th><th>Price</th><th>Sold</th><th>Remaining</th><th>Sell-through</th><th>Seating</th></tr></thead>
          <tbody>
            {types.data?.map((t) => {
              const stats = a?.ticket_types.find((x) => x.ticket_type_id === t.id);
              return (
                <tr key={t.id}>
                  <td>{t.name}</td><td>{money(t.price)}</td><td>{stats?.sold ?? 0}</td><td>{t.remaining_tickets}</td>
                  <td>{stats ? percent(stats.sell_through_rate) : "0%"}</td>
                  <td>{seated.has(t.id) ? "Assigned seats"
                    : t.remaining_tickets === t.total_tickets
                      ? <button className="btn btn-ghost btn-sm" onClick={() => setLayoutFor(t)}>Add seat map</button>
                      : "General admission"}</td>
                </tr>
              );
            })}
            {types.data?.length === 0 && <tr><td colSpan={6} className="muted">None yet.</td></tr>}
          </tbody>
        </table>
        <form className="form inline-form" onSubmit={addTicketType}>
          <input required placeholder="Name (e.g. VIP)" value={tt.name} onChange={(e) => setTt({ ...tt, name: e.target.value })} />
          <input required placeholder="Description" value={tt.description} onChange={(e) => setTt({ ...tt, description: e.target.value })} />
          <input required type="number" min="0" step="0.01" placeholder="Price ₹" value={tt.price} onChange={(e) => setTt({ ...tt, price: e.target.value })} />
          <input required type="number" min="1" placeholder="Quantity" value={tt.total_tickets} onChange={(e) => setTt({ ...tt, total_tickets: Number(e.target.value) })} />
          <button className="btn btn-primary">Add</button>
        </form>
        <Alert>{ttError}</Alert>
      </section>

      {event.data.canceled_at ? (
        <Alert kind="error">You cancelled this event{event.data.cancel_reason ? ` (${event.data.cancel_reason})` : ""}. Every booking is refunded automatically.</Alert>
      ) : null}

      <section className="card">
        <h2>Promo codes</h2>
        {promos.data?.length ? (
          <table className="table">
            <thead><tr><th>Code</th><th>Discount</th><th>Used</th></tr></thead>
            <tbody>{promos.data.map((p) => (
              <tr key={p.id}><td><code>{p.code}</code></td><td>{p.percent_off}% off</td><td>{p.used_count} / {p.max_uses}</td></tr>
            ))}</tbody>
          </table>
        ) : <p className="muted">No promo codes yet.</p>}
        <form className="form inline-form" onSubmit={addPromo}>
          <input required placeholder="Code (e.g. EARLY20)" pattern="[A-Za-z0-9_-]{3,30}" value={newPromo.code} onChange={(e) => setNewPromo({ ...newPromo, code: e.target.value })} />
          <input required type="number" min={1} max={90} placeholder="% off" value={newPromo.percent} onChange={(e) => setNewPromo({ ...newPromo, percent: e.target.value })} />
          <input required type="number" min={1} placeholder="Max uses" value={newPromo.uses} onChange={(e) => setNewPromo({ ...newPromo, uses: e.target.value })} />
          <button className="btn btn-primary">Create code</button>
        </form>
        <Alert>{promoError}</Alert>
      </section>

      <section className="card">
        <h2>Bookings</h2>
        {bookings.data?.length === 0 ? <p className="muted">No bookings yet.</p> : (
          <table className="table">
            <thead><tr><th>Buyer</th><th>Ticket</th><th>Qty</th></tr></thead>
            <tbody>
              {bookings.data?.map((b) => (
                <tr key={b.id}><td>{b.user.email}</td><td>{b.ticket_type.name}</td><td>{b.ticket_quantity}</td></tr>
              ))}
            </tbody>
          </table>
        )}
        <Alert>{bookings.error}</Alert>
      </section>

      {layoutFor && (
        <ConfirmDialog title={`Seat map for ${layoutFor.name}`} confirmLabel="Create seat map" busy={layoutBusy}
          onCancel={closeLayout} onConfirm={createLayout}>
          <p className="muted">Buyers will pick exact seats. Rows × seats per row must equal {layoutFor.total_tickets}.</p>
          <div className="inline-form">
            <input type="number" min={1} max={52} aria-label="Rows" placeholder="Rows" value={layout.rows} onChange={(e) => setLayout({ ...layout, rows: e.target.value })} />
            <input type="number" min={1} max={60} aria-label="Seats per row" placeholder="Seats per row" value={layout.perRow} onChange={(e) => setLayout({ ...layout, perRow: e.target.value })} />
          </div>
          <p className="small muted">= {Number(layout.rows) * Number(layout.perRow) || 0} seats</p>
          <Alert>{layoutError}</Alert>
        </ConfirmDialog>
      )}

      {!event.data.canceled_at && (
        <section className="card danger-zone">
          <h2>Cancel event</h2>
          <p className="muted small">Stops sales immediately and refunds every buyer in full. This can't be undone.</p>
          <button className="btn btn-danger" onClick={() => setConfirmCancel(true)}>Cancel this event</button>
        </section>
      )}
      {confirmCancel && (
        <ConfirmDialog title="Cancel this event?" confirmLabel="Cancel event and refund everyone" danger busy={cancelBusy}
          onCancel={closeConfirm} onConfirm={cancelEvent}>
          <p className="muted">Ticket sales stop now, and every buyer gets a full refund automatically.</p>
          <div className="field">
            <label htmlFor="reason">Reason shown to buyers (optional)</label>
            <input id="reason" maxLength={300} value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} placeholder="e.g. The artist is unwell" />
          </div>
          <Alert>{cancelError}</Alert>
        </ConfirmDialog>
      )}
    </>
  );
}
