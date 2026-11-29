import { BrowserRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "./auth";
import Layout from "./components/Layout";
import RequireAuth from "./components/RequireAuth";
import Events from "./pages/Events";
import EventDetail from "./pages/EventDetail";
import Checkout from "./pages/Checkout";
import MyTickets from "./pages/MyTickets";
import Login from "./pages/Login";
import Signup from "./pages/Signup";
import Organizer from "./pages/Organizer";
import OrganizerEvent from "./pages/OrganizerEvent";
import Account from "./pages/Account";
import ForgotPassword from "./pages/ForgotPassword";
import ResetPassword from "./pages/ResetPassword";
import VerifyEmail from "./pages/VerifyEmail";
import { Empty } from "./components/ui";

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Events />} />
            <Route path="events/:id" element={<EventDetail />} />
            <Route path="login" element={<Login />} />
            <Route path="signup" element={<Signup />} />
            <Route path="forgot-password" element={<ForgotPassword />} />
            <Route path="reset-password" element={<ResetPassword />} />
            <Route path="verify-email" element={<VerifyEmail />} />
            <Route path="account" element={<RequireAuth><Account /></RequireAuth>} />
            <Route path="checkout/:id" element={<RequireAuth><Checkout /></RequireAuth>} />
            <Route path="tickets" element={<RequireAuth><MyTickets /></RequireAuth>} />
            <Route path="organizer" element={<RequireAuth organizer><Organizer /></RequireAuth>} />
            <Route path="organizer/events/:id" element={<RequireAuth organizer><OrganizerEvent /></RequireAuth>} />
            <Route path="*" element={<Empty title="Page not found" />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
}
