import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { Alert, Spinner } from "../components/ui";
import { PasswordField, StrengthMeter, passwordProblem } from "../components/authui";
import { utc } from "../format";
import { useLoad } from "../hooks";

/** "Chrome on Windows" from a user-agent string; good enough for a list. */
function describeDevice(agent: string | null): string {
  if (!agent) return "Unknown device";
  const browser = /Edg\//.test(agent) ? "Edge" : /OPR\//.test(agent) ? "Opera" : /Chrome\//.test(agent) ? "Chrome"
    : /Firefox\//.test(agent) ? "Firefox" : /Safari\//.test(agent) ? "Safari" : /python|curl|httpx/i.test(agent) ? "API client" : "Browser";
  const os = /Android/.test(agent) ? "Android" : /iPhone|iPad/.test(agent) ? "iOS" : /Windows/.test(agent) ? "Windows"
    : /Mac OS X/.test(agent) ? "macOS" : /Linux/.test(agent) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}

function ago(iso: string): string {
  const minutes = Math.round((Date.now() - utc(iso).getTime()) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  return hours < 24 ? `${hours} h ago` : `${Math.round(hours / 24)} days ago`;
}

export default function Account() {
  const { user, forget } = useAuth();
  const navigate = useNavigate();
  const sessions = useLoad(api.sessions);
  const [pw, setPw] = useState({ current: "", next: "", confirm: "" });
  const [pwError, setPwError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sessionError, setSessionError] = useState<string | null>(null);

  // Navigate first, then clear the user: clearing first lets the route guard
  // redirect on its own. The notice travels both ways, so it shows either way.
  const signOutAndGo = (message: string) => {
    navigate("/login", { replace: true, state: { message } });
    forget(message);
  };

  async function changePassword(e: FormEvent) {
    e.preventDefault();
    const problem = passwordProblem(pw.next, user?.email, user?.username);
    if (problem) { setPwError(`New password: ${problem.toLowerCase()}.`); return; }
    if (pw.next !== pw.confirm) { setPwError("New passwords don't match."); return; }
    setBusy(true);
    setPwError(null);
    try {
      await api.changePassword(pw.current, pw.next);
      signOutAndGo("Password changed. Sign in with your new password; every device was signed out.");
    } catch (err) {
      setPwError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function revoke(id: string) {
    setSessionError(null);
    try { await api.revokeSession(id); sessions.reload(); } catch (err) { setSessionError((err as Error).message); }
  }

  async function signOutEverywhere() {
    try { await api.logoutEverywhere(); } finally { signOutAndGo("You've been signed out on every device."); }
  }

  if (!user) return <Spinner />;
  return (
    <div className="account">
      <h1>Account</h1>
      <section className="card profile">
        <div className="avatar" aria-hidden="true">{user.username.slice(0, 1).toUpperCase()}</div>
        <div>
          <strong>{user.username}</strong>
          <p className="muted">{user.email}</p>
          <span className="badge badge-role">{user.role.name}{user.is_superuser ? " · admin" : ""}</span>
        </div>
      </section>

      <div className="two-col">
        <section className="card">
          <h2>Change password</h2>
          <form className="form" onSubmit={changePassword}>
            <PasswordField label="Current password" value={pw.current} onChange={(v) => setPw({ ...pw, current: v })} autoComplete="current-password" />
            <PasswordField label="New password" value={pw.next} onChange={(v) => setPw({ ...pw, next: v })} autoComplete="new-password" describedBy="new-pw-strength" />
            <StrengthMeter id="new-pw-strength" password={pw.next} email={user.email} username={user.username} />
            <PasswordField label="Confirm new password" value={pw.confirm} onChange={(v) => setPw({ ...pw, confirm: v })} autoComplete="new-password" />
            <Alert>{pwError}</Alert>
            <button className="btn btn-primary" disabled={busy}>{busy ? "Saving…" : "Change password"}</button>
            <p className="muted small">This signs you out everywhere, including here.</p>
          </form>
        </section>

        <section className="card">
          <h2>Where you're signed in</h2>
          {sessions.loading && <Spinner />}
          <ul className="session-list">
            {sessions.data?.map((s) => (
              <li key={s.id}>
                <div>
                  <strong>{describeDevice(s.user_agent)}</strong>
                  {s.current && <span className="badge badge-completed">This device</span>}
                  <p className="muted small">{s.ip_address ?? "unknown IP"} · active {ago(s.last_active_at)} · signed in {ago(s.signed_in_at)}</p>
                </div>
                {!s.current && <button className="btn btn-ghost btn-sm" onClick={() => revoke(s.id)}>Sign out</button>}
              </li>
            ))}
          </ul>
          <Alert>{sessionError ?? sessions.error}</Alert>
          <button className="btn btn-ghost danger" onClick={signOutEverywhere}>Sign out everywhere</button>
        </section>
      </div>
    </div>
  );
}
