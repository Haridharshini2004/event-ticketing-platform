import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { Alert, Empty, EventImage, Spinner } from "../components/ui";
import { eventDate } from "../format";
import { eventPhoto } from "../eventPhotos";
import { useLoad } from "../hooks";

const blank = { name: "", description: "", venue: "", location: "", start_time: "", end_time: "", timezone: Intl.DateTimeFormat().resolvedOptions().timeZone, total_tickets: 100, high_demand: false };

export default function Organizer() {
  const events = useLoad(api.myEvents);
  const navigate = useNavigate();
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(blank);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (key: keyof typeof blank) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });

  async function create(e: FormEvent) {
    e.preventDefault();
    if (form.end_time <= form.start_time) { setError("The event must end after it starts."); return; }
    setBusy(true);
    setError(null);
    try {
      const created = await api.createEvent({ ...form, total_tickets: Number(form.total_tickets) });
      navigate(`/organizer/events/${created.id}`, { state: { created: true } });
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="page-head">
        <h1>Your events</h1>
        <button className="btn btn-primary" onClick={() => setShowForm(!showForm)}>{showForm ? "Cancel" : "+ New event"}</button>
      </div>

      {showForm && (
        <form className="card form form-grid" onSubmit={create}>
          <label className="span-2">Event name<input required maxLength={100} value={form.name} onChange={set("name")} /></label>
          <label className="span-2">Description<textarea required rows={3} value={form.description} onChange={set("description")} /></label>
          <label>Venue<input required value={form.venue} onChange={set("venue")} /></label>
          <label>City<input required value={form.location} onChange={set("location")} /></label>
          <label>Starts<input type="datetime-local" required value={form.start_time} onChange={set("start_time")} /></label>
          <label>Ends<input type="datetime-local" required value={form.end_time} onChange={set("end_time")} /></label>
          <label className="span-2">Venue time zone<input required maxLength={64} placeholder="Asia/Kolkata" value={form.timezone} onChange={set("timezone")} /></label>
          <label>Capacity<input type="number" min={1} required value={form.total_tickets} onChange={set("total_tickets")} /></label>
          <label className="check">
            <input type="checkbox" checked={form.high_demand} onChange={(e) => setForm({ ...form, high_demand: e.target.checked })} />
            High demand: buyers join a waiting queue
          </label>
          <div className="span-2"><Alert>{error}</Alert></div>
          <button className="btn btn-primary span-2" disabled={busy}>{busy ? "Creating…" : "Create event"}</button>
        </form>
      )}

      {events.loading && <Spinner />}
      <Alert>{events.error}</Alert>
      {events.data?.length === 0 && !showForm && <Empty title="No events yet"><p className="muted">Create your first event to start selling.</p></Empty>}
      <div className="org-list">
        {events.data?.map((e) => (
          <Link key={e.id} to={`/organizer/events/${e.id}`} className="org-row card">
            <EventImage src={eventPhoto(e)} alt="" className="org-thumb" />
            <div>
              <strong>{e.name}</strong>{e.canceled_at && <span className="badge badge-canceled inline-badge">Cancelled</span>}
              <p className="muted small">{eventDate(e.start_time)} · {e.venue}</p>
            </div>
            <span className="muted">Manage →</span>
          </Link>
        ))}
      </div>
    </>
  );
}
