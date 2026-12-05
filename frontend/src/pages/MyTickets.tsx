import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Alert, ConfirmDialog, Countdown, Empty, Spinner, StatusBadge } from "../components/ui";
import type { MyReservation } from "../types";
import { eventDate, money, utc } from "../format";
import { useFlash, useLoad } from "../hooks";

function QrModal({ reservationId, onClose }: { reservationId: string; onClose: () => void }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let objectUrl: string | null = null;
    api.ticketQr(reservationId)
      .then((blob) => { objectUrl = URL.createObjectURL(blob); setUrl(objectUrl); })
      .catch((e: Error) => setError(e.message));
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => { if (objectUrl) URL.revokeObjectURL(objectUrl); window.removeEventListener("keydown", onKey); };
  }, [reservationId, onClose]);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal card" role="dialog" aria-label="Ticket QR code" onClick={(e) => e.stopPropagation()}>
        <h2>Your entry pass</h2>
        {url ? <img src={url} alt="Ticket QR code" className="qr" /> : error ? <Alert>{error}</Alert> : <Spinner />}
        <p className="muted small center">Show this at the door. Each pass admits once.</p>
        <button className="btn btn-ghost btn-block" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}

export default function MyTickets() {
  const { data, error, loading, reload } = useLoad(api.myReservations);
  const justPaid = useFlash<string>("paid");
  const [qrFor, setQrFor] = useState<string | null>(null);
  const closeQr = useCallback(() => setQrFor(null), []);
  const [cancelling, setCancelling] = useState<MyReservation | null>(null);
  const [transferring, setTransferring] = useState<MyReservation | null>(null);
  const closeTransfer = useCallback(() => setTransferring(null), []);
  const [recipient, setRecipient] = useState("");
  const [transferError, setTransferError] = useState<string | null>(null);

  async function confirmTransfer() {
    if (!transferring) return;
    setBusy(true);
    setTransferError(null);
    try {
      const outcome = await api.transferBooking(transferring.id, recipient.trim());
      setResult({ kind: "success", text: `${outcome.detail} Your pass for it no longer works.` });
      setTransferring(null);
      setRecipient("");
      reload();
    } catch (err) {
      setTransferError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const closeCancel = useCallback(() => setCancelling(null), []);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  async function confirmCancel() {
    if (!cancelling) return;
    setBusy(true);
    try {
      const outcome = await api.cancelBooking(cancelling.id);
      setResult({ kind: "success", text: outcome.status === "refunded"
        ? `Booking cancelled. ${money(outcome.refunded_amount)} is on its way back to you.`
        : "Hold released. The seats are back on sale." });
      reload();
    } catch (err) {
      setResult({ kind: "error", text: (err as Error).message });
    } finally {
      setBusy(false);
      setCancelling(null);
    }
  }

  return (
    <>
      <h1>My tickets</h1>
      {justPaid && <Alert kind="success">Payment successful! Your tickets are ready.</Alert>}
      {result && <Alert kind={result.kind}>{result.text}</Alert>}
      {loading && <Spinner />}
      <Alert>{error}</Alert>
      {data?.length === 0 && <Empty title="No tickets yet"><Link to="/" className="btn btn-primary">Browse events</Link></Empty>}
      <div className="ticket-list">
        {data?.map((r) => {
          const holdActive = r.status === "confirmed" && utc(r.expires_at).getTime() > Date.now();
          return (
            <article key={r.id} className={`ticket card${r.id === justPaid ? " highlight" : ""}`}>
              <div className="ticket-main">
                <StatusBadge status={holdActive || r.status !== "confirmed" ? r.status : "expired"} />
                <h3><Link to={`/events/${r.event_id}`}>{r.event_name}</Link></h3>
                <p className="muted">{eventDate(r.event_start_time)} ({r.event_timezone}) · {r.venue}, {r.location}</p>
                <p>{r.ticket_quantity} × {r.ticket_type_name} · <strong>{money(r.total_price)}</strong></p>
                {r.seats.length > 0 && <p className="small">Seats: <strong>{r.seats.join(", ")}</strong></p>}
                {r.received_by_transfer && <p className="small muted">Sent to you by a friend</p>}
                {r.checked_in_at && <p className="small success">Checked in {utc(r.checked_in_at).toLocaleString("en-IN")}</p>}
                {r.event_canceled && <p className="small warn">The organizer cancelled this event{r.status === "refunded" ? "; you've been refunded in full." : "."}</p>}
                {r.status === "completed" && r.can_cancel && r.refundable_until && (
                  <p className="small muted">Free cancellation until {eventDate(utc(r.refundable_until).toISOString())} your time</p>
                )}
              </div>
              <div className="ticket-actions">
                {r.status === "completed" && <button className="btn btn-primary" onClick={() => setQrFor(r.id)}>Show QR</button>}
                {holdActive && (
                  <>
                    <span className="small muted">Hold ends in <Countdown until={r.expires_at} /></span>
                    <Link className="btn btn-primary" to={`/checkout/${r.id}`}>Pay now</Link>
                  </>
                )}
                {r.status === "completed" && !r.checked_in_at && !r.event_canceled && (
                  <button className="btn btn-ghost btn-sm" onClick={() => { setTransferring(r); setTransferError(null); }}>Transfer</button>
                )}
                {r.can_cancel && <button className="btn btn-ghost btn-sm" onClick={() => setCancelling(r)}>Cancel booking</button>}
              </div>
            </article>
          );
        })}
      </div>
      {qrFor && <QrModal reservationId={qrFor} onClose={closeQr} />}
      {transferring && (
        <ConfirmDialog title="Send this ticket to a friend" confirmLabel="Transfer ticket" busy={busy}
          onConfirm={confirmTransfer} onCancel={closeTransfer}>
          <p><strong>{transferring.event_name}</strong>: {transferring.ticket_quantity} × {transferring.ticket_type_name}{transferring.seats.length ? ` (seats ${transferring.seats.join(", ")})` : ""}</p>
          <div className="field">
            <label htmlFor="recipient">Their TicketFlow account email</label>
            <input id="recipient" type="email" required value={recipient} onChange={(e) => setRecipient(e.target.value)} autoFocus />
          </div>
          <p className="muted small">They get a new pass instantly and your QR code stops working. Transferred tickets can't be refunded.</p>
          <Alert>{transferError}</Alert>
        </ConfirmDialog>
      )}
      {cancelling && (
        <ConfirmDialog
          title={cancelling.status === "completed" ? "Cancel and get a refund?" : "Release these seats?"}
          confirmLabel={cancelling.status === "completed" ? `Cancel and refund ${money(cancelling.total_price)}` : "Release seats"}
          danger busy={busy} onConfirm={confirmCancel} onCancel={closeCancel}>
          <p><strong>{cancelling.event_name}</strong>: {cancelling.ticket_quantity} × {cancelling.ticket_type_name}</p>
          {cancelling.status === "completed"
            ? <p className="muted">You'll get a full refund of {money(cancelling.total_price)} to your original payment method. Your tickets stop working immediately. This can't be undone.</p>
            : <p className="muted">You haven't paid yet, so nothing is charged. The seats go back on sale.</p>}
        </ConfirmDialog>
      )}
    </>
  );
}
