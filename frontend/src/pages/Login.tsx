import { useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../auth";
import { Alert } from "../components/ui";
import { AuthShell, PasswordField } from "../components/authui";

export default function Login() {
  const { login, notice } = useAuth();
  const navigate = useNavigate();
  const state = useLocation().state as { from?: string; message?: string } | null;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email.trim(), password);
      navigate(state?.from ?? "/", { replace: true });
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell title="Welcome back" subtitle="Sign in to book tickets and see your passes."
      footer={<>New here? <Link to="/signup">Create an account</Link></>}>
      {(state?.message || notice) && <Alert kind="info">{state?.message ?? notice}</Alert>}
      <form onSubmit={submit} className="form">
        <div className="field">
          <label htmlFor="email">Email</label>
          <input id="email" type="email" required autoComplete="email" autoFocus value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <PasswordField label="Password" value={password} onChange={setPassword} autoComplete="current-password" />
        <div className="form-row-end"><Link to="/forgot-password" className="small">Forgot password?</Link></div>
        <Alert>{error}</Alert>
        <button className="btn btn-primary btn-block btn-lg" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
    </AuthShell>
  );
}
