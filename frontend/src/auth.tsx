import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, refreshSession, session, setSessionEndedHandler, type WebToken } from "./api";
import type { User } from "./types";

interface AuthState {
  user: User | null;
  loading: boolean;
  /** Set when the session ended on its own (expired, revoked elsewhere). */
  notice: string | null;
  /** Resolves to an MFA challenge token when a second step is needed. */
  login: (email: string, password: string) => Promise<string | null>;
  completeSecondFactor: (mfaToken: string, code: string) => Promise<void>;
  logout: () => Promise<void>;
  /** Clears local state without a server call (after "sign out everywhere"). */
  forget: (notice?: string) => void;
  /** Re-reads the profile (e.g. after verifying the email). */
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);

  const forget = useCallback((message?: string) => {
    session.set(null);
    setUser(null);
    setNotice(message ?? null);
  }, []);

  useEffect(() => {
    setSessionEndedHandler(() => forget("Your session ended. Please sign in again."));
    // Restore the session from the httpOnly refresh cookie on page load.
    refreshSession().then((data) => setUser(data?.user ?? null)).finally(() => setLoading(false));
  }, [forget]);

  const start = (data: WebToken) => {
    session.set(data.access_token);
    setUser(data.user);
    setNotice(null);
  };

  const login = async (email: string, password: string) => {
    const data = await api.login(email, password);
    if ("mfa_required" in data) return data.mfa_token;
    start(data);
    return null;
  };

  const completeSecondFactor = async (mfaToken: string, code: string) => {
    start(await api.loginSecondFactor(mfaToken, code));
  };

  const logout = async () => {
    try { await api.logout(); } finally { forget(); }
  };

  const refreshUser = useCallback(async () => {
    if (session.has()) setUser(await api.me());
  }, []);

  return <AuthContext.Provider value={{ user, loading, notice, login, completeSecondFactor, logout, forget, refreshUser }}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
