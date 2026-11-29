import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import { useState } from "react";
import { api } from "../api";
import { useAuth } from "../auth";

function VerifyBanner({ email }: { email: string }) {
  const [message, setMessage] = useState<string | null>(null);
  return (
    <div className="verify-banner" role="status">
      <div className="container verify-inner">
        <span>{message ?? <>Confirm your email (<strong>{email}</strong>) to start booking. Check your inbox.</>}</span>
        {!message && (
          <button className="btn btn-ghost btn-sm" onClick={() =>
            api.resendVerification().then((r) => setMessage(r.detail)).catch((e: Error) => setMessage(e.message))}>
            Resend link
          </button>
        )}
      </div>
    </div>
  );
}

export default function Layout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const isOrganizer = user?.role.code === "ORG" || user?.is_superuser;

  return (
    <>
      <header className="topbar">
        <div className="container topbar-inner">
          <Link to="/" className="brand">
            <svg width="26" height="26" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="7" fill="currentColor" /><path d="M8 11h16v3a2 2 0 0 0 0 4v3H8v-3a2 2 0 0 0 0-4z" fill="#fff" /></svg>
            <span className="brand-text">TicketFlow</span>
          </Link>
          <nav className="nav">
            <NavLink to="/" end>Events</NavLink>
            {user && <NavLink to="/tickets">My tickets</NavLink>}
            {isOrganizer && <NavLink to="/organizer">Organizer</NavLink>}
            {user ? (
              <div className="nav-user">
                <NavLink to="/account" className="nav-account" title={user.email}>
                  <span className="avatar avatar-sm" aria-hidden="true">{user.username.slice(0, 1).toUpperCase()}</span>
                  <span className="nav-email">{user.username}</span>
                </NavLink>
                <button className="btn btn-ghost btn-sm" onClick={async () => { await logout(); navigate("/"); }}>Log out</button>
              </div>
            ) : (
              <>
                <NavLink to="/login">Log in</NavLink>
                <Link to="/signup" className="btn btn-primary btn-sm">Sign up</Link>
              </>
            )}
          </nav>
        </div>
      </header>
      {user && !user.email_verified && <VerifyBanner email={user.email} />}
      <main className="container main"><Outlet /></main>
    </>
  );
}
