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
  const label: Record<string, string> = { completed: "Paid", confirmed: "Awaiting payment", canceled: "Expired" };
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
