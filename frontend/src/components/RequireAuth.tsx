import { Navigate, useLocation } from "react-router-dom";
import type { ReactNode } from "react";
import { useAuth } from "../auth";
import { Spinner } from "./ui";

export default function RequireAuth({ children, organizer = false }: { children: ReactNode; organizer?: boolean }) {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) return <Spinner />;
  if (!user) return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  if (organizer && user.role.code !== "ORG" && !user.is_superuser) return <Navigate to="/" replace />;
  return <>{children}</>;
}
