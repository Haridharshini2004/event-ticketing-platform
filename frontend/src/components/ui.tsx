import { useEffect, useState, type ReactNode } from "react";
import { utc } from "../format";

export function Alert({ kind = "error", children }: { kind?: "error" | "success" | "info"; children: ReactNode }) {
  if (!children) return null;
  return <div className={`alert alert-${kind}`} role={kind === "error" ? "alert" : "status"}>{children}</div>;
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return <div className="spinner" role="status"><span className="spinner-dot" />{label}…</div>;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><h3>{title}</h3>{children}</div>;
}

export function StatusBadge({ status }: { status: string }) {
  const label: Record<string, string> = { completed: "Paid", confirmed: "Awaiting payment", canceled: "Cancelled", refunded: "Refunded", expired: "Expired" };
  return <span className={`badge badge-${status}`}>{label[status] ?? status}</span>;
}

/** Counts down to an API (naive UTC) timestamp; calls onExpire once at zero. */
export function Countdown({ until, onExpire }: { until: string; onExpire?: () => void }) {
  const end = utc(until).getTime();
  const [left, setLeft] = useState(() => end - Date.now());
  useEffect(() => {
    const id = setInterval(() => {
      const ms = end - Date.now();
      setLeft(ms);
      if (ms <= 0) { clearInterval(id); onExpire?.(); }
    }, 1000);
    return () => clearInterval(id);
  }, [end, onExpire]);
  if (left <= 0) return <span className="countdown expired">expired</span>;
  const s = Math.floor(left / 1000);
  return <span className={`countdown${s < 120 ? " urgent" : ""}`}>{Math.floor(s / 60)}:{String(s % 60).padStart(2, "0")}</span>;
}

const TicketIcon = () => (
  <svg viewBox="0 0 24 24" width="40" height="40" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
    <path d="M3 8.5V6a1 1 0 0 1 1-1h16a1 1 0 0 1 1 1v2.5a2.5 2.5 0 0 0 0 5V16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-2.5a2.5 2.5 0 0 0 0-5Z" />
    <path d="M14 5v12" strokeDasharray="2 2" />
  </svg>
);

/** The event's photo, or a neutral placeholder when it has none. */
export function EventImage({ src, alt, className = "" }: { src?: string | null; alt: string; className?: string }) {
  const [failed, setFailed] = useState(false);
  if (!src || failed) {
    return <div className={`event-img placeholder ${className}`} role="img" aria-label={alt}><TicketIcon /></div>;
  }
  return <img className={`event-img ${className}`} src={src} alt={alt} loading="lazy" decoding="async" onError={() => setFailed(true)} />;
}

/** A small confirm dialog; resolves the choice through onConfirm/onCancel. */
export function ConfirmDialog({ title, children, confirmLabel, danger, busy, onConfirm, onCancel }: {
  title: string; children: ReactNode; confirmLabel: string; danger?: boolean; busy?: boolean;
  onConfirm: () => void; onCancel: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onCancel();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div className="modal-backdrop" onClick={onCancel}>
      <div className="modal card dialog" role="alertdialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}>
        <h2>{title}</h2>
        <div className="dialog-body">{children}</div>
        <div className="dialog-actions">
          <button className="btn btn-ghost" onClick={onCancel} disabled={busy}>Keep it</button>
          <button className={`btn ${danger ? "btn-danger" : "btn-primary"}`} onClick={onConfirm} disabled={busy} autoFocus>
            {busy ? "Working…" : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
