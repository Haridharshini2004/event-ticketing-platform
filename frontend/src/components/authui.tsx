import { useId, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

/** Split layout: form on one side, an event photo on the other (hidden on phones). */
export function AuthShell({ title, subtitle, children, footer }: {
  title: string; subtitle?: string; children: ReactNode; footer?: ReactNode;
}) {
  return (
    <div className="auth-shell card">
      <div className="auth-form">
        <h1>{title}</h1>
        {subtitle && <p className="muted auth-subtitle">{subtitle}</p>}
        {children}
        {footer && <div className="auth-footer muted">{footer}</div>}
      </div>
      <div className="auth-art" aria-hidden="true">
        <img src="/event-photos/music-3.jpg" alt="" />
        <div className="auth-art-text">
          <strong>Your next night out starts here.</strong>
          <span>Seats held while you pay. Never oversold, never charged twice.</span>
        </div>
      </div>
    </div>
  );
}

export function PasswordField({ label, value, onChange, autoComplete, describedBy, minLength }: {
  label: string; value: string; onChange: (v: string) => void;
  autoComplete: "current-password" | "new-password"; describedBy?: string; minLength?: number;
}) {
  const [visible, setVisible] = useState(false);
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <div className="password-input">
        <input id={id} type={visible ? "text" : "password"} required minLength={minLength}
          autoComplete={autoComplete} value={value} aria-describedby={describedBy}
          onChange={(e) => onChange(e.target.value)} />
        <button type="button" className="reveal" onClick={() => setVisible(!visible)}
          aria-label={visible ? "Hide password" : "Show password"} aria-pressed={visible}>
          {visible ? "Hide" : "Show"}
        </button>
      </div>
    </div>
  );
}

// Mirrors the server's policy (src/auth/password_policy.py) for instant
// feedback. The server stays the authority.
const COMMON = new Set(["password", "password1", "password123", "12345678", "123456789", "qwerty123",
  "iloveyou", "welcome1", "admin123", "abc12345", "abcd1234", "letmein1", "changeme", "test1234", "india123"]);

export function passwordProblem(pw: string, email = "", username = ""): string | null {
  if (pw.length < 8) return "At least 8 characters";
  if (new TextEncoder().encode(pw).length > 72) return "Too long (72 bytes max)";
  const lower = pw.toLowerCase();
  if (COMMON.has(lower) || new Set(lower).size <= 2) return "Too common";
  for (const part of [username.toLowerCase(), email.toLowerCase().split("@")[0]]) {
    if (part.length >= 3 && lower.includes(part)) return "Shouldn't contain your username or email";
  }
  return null;
}

function score(pw: string): number {
  let points = Math.min(pw.length, 20) / 4;                // length matters most
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) points += 1;
  if (/\d/.test(pw)) points += 1;
  if (/[^A-Za-z0-9]/.test(pw)) points += 1;
  if (/\s/.test(pw) && pw.trim().split(/\s+/).length >= 3) points += 2; // passphrase
  return Math.min(4, Math.floor(points / 2));
}

export function StrengthMeter({ password, email, username, id }: { password: string; email?: string; username?: string; id: string }) {
  if (!password) return <p id={id} className="hint muted">Use 8+ characters. A short phrase like “tea at four o’clock” is strong and easy to remember.</p>;
  const problem = passwordProblem(password, email, username);
  const level = problem ? 0 : Math.max(1, score(password));
  const labels = ["Not allowed", "Weak", "Fair", "Good", "Strong"];
  return (
    <div id={id} className="strength" aria-live="polite">
      <div className={`strength-bar level-${level}`}><span style={{ width: `${level * 25}%` }} /></div>
      <span className={problem ? "hint error-text" : "hint muted"}>{problem ?? labels[level]}</span>
    </div>
  );
}

export const BackToLogin = () => <Link to="/login">Back to sign in</Link>;
