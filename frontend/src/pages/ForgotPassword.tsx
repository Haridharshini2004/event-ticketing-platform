import { useState, type FormEvent } from "react";
import { api } from "../api";
import { Alert } from "../components/ui";
import { AuthShell, BackToLogin } from "../components/authui";

export default function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setSent((await api.requestPasswordReset(email.trim())).detail);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell title="Reset your password" subtitle="Enter your account's email and we'll send you a reset link."
      footer={<BackToLogin />}>
      {sent ? (
        <Alert kind="success">{sent} The link works once and expires in 30 minutes.</Alert>
      ) : (
        <form onSubmit={submit} className="form">
          <div className="field">
            <label htmlFor="email">Email</label>
            <input id="email" type="email" required autoComplete="email" autoFocus value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <Alert>{error}</Alert>
          <button className="btn btn-primary btn-block btn-lg" disabled={busy}>{busy ? "Sending…" : "Send reset link"}</button>
        </form>
      )}
    </AuthShell>
  );
}
