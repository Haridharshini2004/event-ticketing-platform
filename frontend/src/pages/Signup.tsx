import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { Alert } from "../components/ui";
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
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (form.password !== form.confirm_password) { setError("Passwords don't match."); return; }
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
    <div className="auth-card card">
      <h1>Create an account</h1>
      <form onSubmit={submit} className="form">
        <fieldset className="role-picker">
          <legend>I want to</legend>
          {(roles.data ?? []).map((role) => (
            <label key={role.id} className={`role-option${form.role_id === role.id ? " selected" : ""}`}>
              <input type="radio" name="role" required value={role.id} checked={form.role_id === role.id} onChange={set("role_id")} />
              <strong>{role.code === "ORG" ? "Host events" : "Buy tickets"}</strong>
              <span className="muted">{role.code === "ORG" ? "Organizer" : "Attendee"}</span>
            </label>
          ))}
        </fieldset>
        <label>Username<input required minLength={3} maxLength={10} pattern="[A-Za-z0-9_]+" title="3-10 letters, digits or _" value={form.username} onChange={set("username")} /></label>
        <label>Email<input type="email" required autoComplete="email" value={form.email} onChange={set("email")} /></label>
        <label>Password<input type="password" required minLength={8} autoComplete="new-password" value={form.password} onChange={set("password")} /></label>
        <label>Confirm password<input type="password" required minLength={8} autoComplete="new-password" value={form.confirm_password} onChange={set("confirm_password")} /></label>
        <Alert>{error ?? roles.error}</Alert>
        <button className="btn btn-primary btn-block" disabled={busy}>{busy ? "Creating…" : "Create account"}</button>
      </form>
      <p className="muted center">Already have an account? <Link to="/login">Log in</Link></p>
    </div>
  );
}
