import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Alert, Countdown, Empty, Spinner, StatusBadge } from "../components/ui";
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
  const { data, error, loading } = useLoad(api.myReservations);
  const justPaid = useFlash<string>("paid");
  const [qrFor, setQrFor] = useState<string | null>(null);
  const closeQr = useCallback(() => setQrFor(null), []);

  return (
    <>
      <h1>My tickets</h1>
      {justPaid && <Alert kind="success">Payment successful! Your tickets are ready.</Alert>}
      {loading && <Spinner />}
      <Alert>{error}</Alert>
      {data?.length === 0 && <Empty title="No tickets yet"><Link to="/" className="btn btn-primary">Browse events</Link></Empty>}
      <div className="ticket-list">
        {data?.map((r) => {
          const holdActive = r.status === "confirmed" && utc(r.expires_at).getTime() > Date.now();
          return (
            <article key={r.id} className={`ticket card${r.id === justPaid ? " highlight" : ""}`}>
              <div className="ticket-main">
                <StatusBadge status={holdActive || r.status !== "confirmed" ? r.status : "canceled"} />
                <h3><Link to={`/events/${r.event_id}`}>{r.event_name}</Link></h3>
                <p className="muted">{eventDate(r.event_start_time)} · {r.venue}, {r.location}</p>
                <p>{r.ticket_quantity} × {r.ticket_type_name} · <strong>{money(r.total_price)}</strong></p>
                {r.checked_in_at && <p className="small success">Checked in {utc(r.checked_in_at).toLocaleString("en-IN")}</p>}
              </div>
              <div className="ticket-actions">
                {r.status === "completed" && <button className="btn btn-primary" onClick={() => setQrFor(r.id)}>Show QR</button>}
                {holdActive && (
                  <>
                    <span className="small muted">Hold ends in <Countdown until={r.expires_at} /></span>
                    <Link className="btn btn-primary" to={`/checkout/${r.id}`}>Pay now</Link>
                  </>
                )}
              </div>
            </article>
          );
        })}
      </div>
      {qrFor && <QrModal reservationId={qrFor} onClose={closeQr} />}
    </>
  );
}
