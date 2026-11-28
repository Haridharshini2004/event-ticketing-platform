import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Alert, Empty, Spinner } from "../components/ui";
import { eventDate, eventGradient } from "../format";
import { useLoad } from "../hooks";

export default function Events() {
  const { data, error, loading } = useLoad(api.events);
  const [query, setQuery] = useState("");

  const events = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (data ?? [])
      .filter((e) => !q || [e.name, e.location, e.venue].some((f) => f.toLowerCase().includes(q)))
      .sort((a, b) => a.start_time.localeCompare(b.start_time));
  }, [data, query]);

  return (
    <>
      <section className="hero">
        <h1>Find your next event</h1>
        <p>Seats are held for 15 minutes while you pay. No overselling, no double charges.</p>
        <input className="search" type="search" placeholder="Search by name, city or venue" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search events" />
      </section>
      {loading && <Spinner label="Loading events" />}
      <Alert>{error}</Alert>
      {!loading && !error && events.length === 0 && (
        <Empty title={query ? "No events match your search" : "No events yet"}>
          {!query && <p className="muted">Organizers can create one from the Organizer page.</p>}
        </Empty>
      )}
      <div className="grid">
        {events.map((e) => (
          <Link key={e.id} to={`/events/${e.id}`} className="event-card card">
            <div className="event-cover" style={{ background: eventGradient(e.id) }}>
              {e.high_demand && <span className="badge badge-hot">High demand</span>}
            </div>
            <div className="event-body">
              <p className="event-date">{eventDate(e.start_time)}</p>
              <h3>{e.name}</h3>
              <p className="muted">{e.venue} · {e.location}</p>
            </div>
          </Link>
        ))}
      </div>
    </>
  );
}
