import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { Alert, Spinner } from "../components/ui";
import { AuthShell } from "../components/authui";

export default function VerifyEmail() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const { refreshUser } = useAuth();
  const [state, setState] = useState<"working" | "done" | "failed">("working");
  const [error, setError] = useState<string | null>(null);
  const sent = useRef(false); // StrictMode runs effects twice; the link is single-use

  useEffect(() => {
    if (sent.current) return;
    sent.current = true;
    if (!token) { setState("failed"); setError("This link is incomplete."); return; }
    api.verifyEmail(token)
      .then(() => { setState("done"); refreshUser().catch(() => {}); })
      .catch((e: Error) => { setState("failed"); setError(e.message); });
  }, [token, refreshUser]);

  return (
    <AuthShell title="Email verification">
      {state === "working" && <Spinner label="Verifying" />}
      {state === "done" && (
        <>
          <Alert kind="success">Your email is verified. You can book tickets now.</Alert>
          <Link to="/" className="btn btn-primary btn-block">Browse events</Link>
        </>
      )}
      {state === "failed" && (
        <>
          <Alert>{error}</Alert>
          <p className="muted small">Signed in? Use the "Resend link" button in the banner at the top of any page.</p>
        </>
      )}
    </AuthShell>
  );
}
