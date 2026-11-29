import { useCallback, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, newIdempotencyKey } from "../api";
import { useAuth } from "../auth";
import { Alert, Countdown, Spinner } from "../components/ui";
import { money } from "../format";
import { useLoad } from "../hooks";
import { openRazorpay } from "../razorpay";

export default function Checkout() {
  const { id = "" } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();
  const summary = useLoad(() => api.checkout(id), [id]);
  const config = useLoad(api.paymentConfig);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [expired, setExpired] = useState(false);
  // One key for this payment, reused on retry: the server charges at most once.
  const payKey = useRef(newIdempotencyKey());
  const onExpire = useCallback(() => setExpired(true), []);

  async function pay() {
    if (!summary.data || !config.data) return;
    setBusy(true);
    setError(null);
    try {
      if (config.data.provider === "razorpay") {
        const order = await api.razorpayOrder(id);
        const result = await openRazorpay({
          key: order.key_id, order_id: order.order_id, amount: order.amount, currency: order.currency,
          name: "TicketFlow", description: `${summary.data.quantity} × ${summary.data.ticket_type}`,
          prefill: { email: user?.email }, theme: { color: "#4f46e5" },
        });
        if (!result) { setBusy(false); return; } // closed the popup
        await api.razorpayVerify(id, { ...result });
      } else {
        await api.payInstant(id, summary.data.total_price, payKey.current);
      }
      navigate("/tickets", { state: { paid: id } });
    } catch (e) {
      setError((e as Error).message);
      summary.reload();
    } finally {
      setBusy(false);
    }
  }

  if (summary.loading) return <Spinner />;
  if (summary.error || !summary.data) return <Alert>{summary.error ?? "Reservation not found."}</Alert>;
  const s = summary.data;

  if (s.status === "completed") {
    return <div className="card narrow"><h1>Already paid</h1><p>This booking is complete. <Link to="/tickets">See your tickets</Link>.</p></div>;
  }
  if (s.status !== "confirmed" || expired) {
    return (
      <div className="card narrow">
        <h1>Hold expired</h1>
        <p>Seats are held for 15 minutes and have been released.</p>
        <Link className="btn btn-primary" to={`/events/${s.event_id}`}>Try again</Link>
      </div>
    );
  }

  return (
    <div className="card narrow checkout">
      <div className="checkout-head">
        <h1>Checkout</h1>
        <div className="hold">Seats held for <Countdown until={s.expires_at} onExpire={onExpire} /></div>
      </div>
      <h2>{s.event_name}</h2>
      <table className="summary">
        <tbody>
          <tr><td>{s.ticket_type} × {s.quantity}</td><td>{money(s.unit_price)} each</td></tr>
          {Number(s.discount) > 0 && <tr className="discount"><td>Promo discount</td><td>−{money(s.discount)}</td></tr>}
          <tr className="total"><td>Total</td><td>{money(s.total_price)}</td></tr>
        </tbody>
      </table>
      <Alert>{error ?? config.error}</Alert>
      {config.data?.provider === "fake" && (
        <Alert kind="info">Demo mode: no real payment gateway is configured, so this completes instantly.</Alert>
      )}
      <button className="btn btn-primary btn-block btn-lg" disabled={busy || !config.data} onClick={pay}>
        {busy ? "Processing…" : `Pay ${money(s.total_price)}`}
      </button>
      <p className="muted small center">The price is calculated on the server. Paying twice is impossible, even if you click twice.</p>
    </div>
  );
}
