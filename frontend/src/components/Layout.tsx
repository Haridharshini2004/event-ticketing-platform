import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";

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
                <span className="nav-email" title={user.email}>{user.username}</span>
                <button className="btn btn-ghost btn-sm" onClick={() => { logout(); navigate("/"); }}>Log out</button>
                <button className="btn btn-ghost btn-sm nav-secondary" title="Sign out on every device" onClick={async () => {
                  try { await api.logoutEverywhere(); } finally { logout(); navigate("/login"); }
                }}>All devices</button>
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
      <main className="container main"><Outlet /></main>
      <footer className="footer container">
        FastAPI · PostgreSQL · Redis · Celery · React — <a href="/docs" target="_blank" rel="noreferrer">API docs</a>
      </footer>
    </>
  );
}
