import { useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { Alert } from "../components/ui";
import { AuthShell, BackToLogin, PasswordField, StrengthMeter, passwordProblem } from "../components/authui";

export default function ResetPassword() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const problem = passwordProblem(password);
    if (problem) { setError(`Password: ${problem.toLowerCase()}.`); return; }
    if (password !== confirm) { setError("Passwords don't match."); return; }
    setBusy(true);
    setError(null);
    try {
      await api.resetPassword(token, password);
      navigate("/login", { replace: true, state: { message: "Password changed. Sign in with your new password; other devices were signed out." } });
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!token) {
    return (
      <AuthShell title="Link incomplete" footer={<BackToLogin />}>
        <Alert>This reset link is missing its token. <Link to="/forgot-password">Request a new link</Link>.</Alert>
      </AuthShell>
    );
  }
  return (
    <AuthShell title="Choose a new password" subtitle="You'll be signed out on every other device." footer={<BackToLogin />}>
      <form onSubmit={submit} className="form">
        <PasswordField label="New password" value={password} onChange={setPassword} autoComplete="new-password" describedBy="pw-strength" />
        <StrengthMeter id="pw-strength" password={password} />
        <PasswordField label="Confirm new password" value={confirm} onChange={setConfirm} autoComplete="new-password" />
        <Alert>{error}</Alert>
        {error?.includes("expired") && <p className="small"><Link to="/forgot-password">Request a new link</Link></p>}
        <button className="btn btn-primary btn-block btn-lg" disabled={busy}>{busy ? "Saving…" : "Set new password"}</button>
      </form>
    </AuthShell>
  );
}
