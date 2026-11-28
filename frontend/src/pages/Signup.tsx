import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { Alert } from "../components/ui";
import { AuthShell, PasswordField, StrengthMeter, passwordProblem } from "../components/authui";
import { useLoad } from "../hooks";

export default function Signup() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const roles = useLoad(() => api.roles().then((all) => {
    // The API has some duplicate role rows; show each sign-up role once.
    const seen = new Set<string>();
    return all.filter((r) => r.self_assignable && !seen.has(r.code) && seen.add(r.code));
  }));
  const [form, setForm] = useState({ username: "", email: "", password: "", confirm_password: "", role_id: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (key: keyof typeof form) => (value: string) => setForm({ ...form, [key]: value });
  const mismatch = form.confirm_password !== "" && form.confirm_password !== form.password;

  async function submit(e: FormEvent) {
    e.preventDefault();
    const problem = passwordProblem(form.password, form.email, form.username);
    if (problem) { setError(`Password: ${problem.toLowerCase()}.`); return; }
    if (mismatch) { setError("Passwords don't match."); return; }
    setBusy(true);
    setError(null);
    try {
      await api.signup(form);
      await login(form.email, form.password);
      navigate("/");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell title="Create your account" subtitle="It takes a minute. No spam, ever."
      footer={<>Already have an account? <Link to="/login">Sign in</Link></>}>
      <form onSubmit={submit} className="form">
        <fieldset className="role-picker">
          <legend>I want to</legend>
          {(roles.data ?? []).map((role) => (
            <label key={role.id} className={`role-option${form.role_id === role.id ? " selected" : ""}`}>
              <input type="radio" name="role" required value={role.id} checked={form.role_id === role.id} onChange={(e) => set("role_id")(e.target.value)} />
              <strong>{role.code === "ORG" ? "Host events" : "Buy tickets"}</strong>
              <span className="muted">{role.code === "ORG" ? "Organizer" : "Attendee"}</span>
            </label>
          ))}
        </fieldset>
        <div className="field">
          <label htmlFor="username">Username</label>
          <input id="username" required minLength={3} maxLength={10} pattern="[A-Za-z0-9_]+" title="3-10 letters, digits or _"
            autoComplete="username" value={form.username} onChange={(e) => set("username")(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="email">Email</label>
          <input id="email" type="email" required autoComplete="email" value={form.email} onChange={(e) => set("email")(e.target.value)} />
        </div>
        <PasswordField label="Password" value={form.password} onChange={set("password")} autoComplete="new-password" describedBy="pw-strength" />
        <StrengthMeter id="pw-strength" password={form.password} email={form.email} username={form.username} />
        <PasswordField label="Confirm password" value={form.confirm_password} onChange={set("confirm_password")} autoComplete="new-password" />
        {mismatch && <p className="hint error-text">Passwords don't match yet.</p>}
        <Alert>{error ?? roles.error}</Alert>
        <button className="btn btn-primary btn-block btn-lg" disabled={busy}>{busy ? "Creating account…" : "Create account"}</button>
      </form>
    </AuthShell>
  );
}
