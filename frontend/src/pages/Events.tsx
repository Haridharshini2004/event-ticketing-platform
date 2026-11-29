import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Alert, Empty, EventImage, Spinner } from "../components/ui";
import { eventDate } from "../format";
import { eventPhoto } from "../eventPhotos";
import type { EventItem } from "../types";

const PAGE = 24;

export default function Events() {
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [events, setEvents] = useState<EventItem[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Debounce: search once typing pauses, not on every keystroke.
  useEffect(() => {
    const t = setTimeout(() => setSearch(query.trim()), 300);
    return () => clearTimeout(t);
  }, [query]);

  useEffect(() => {
    let current = true; // ignore responses for an outdated search
    setLoading(true);
    setError(null);
    api.events({ limit: PAGE, q: search })
      .then((page) => { if (current) { setEvents(page); setHasMore(page.length === PAGE); } })
      .catch((e: Error) => current && setError(e.message))
      .finally(() => current && setLoading(false));
    return () => { current = false; };
  }, [search]);

  async function loadMore() {
    setLoading(true);
    try {
      const page = await api.events({ limit: PAGE, offset: events.length, q: search });
      setEvents((prev) => [...prev, ...page]);
      setHasMore(page.length === PAGE);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <section className="hero">
        <h1>Find your next event</h1>
        <p>Seats are held for 15 minutes while you pay. No overselling, no double charges.</p>
        <input className="search" type="search" placeholder="Search events, cities or venues (typos are fine)" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search events" />
      </section>
      <Alert>{error}</Alert>
      {!loading && !error && events.length === 0 && (
        <Empty title={search ? "No events match your search" : "No upcoming events"}>
          {!search && <p className="muted">Organizers can create one from the Organizer page.</p>}
        </Empty>
      )}
      <div className="grid">
        {events.map((e) => (
          <Link key={e.id} to={`/events/${e.id}`} className="event-card card">
            <div className="event-cover">
              <EventImage src={eventPhoto(e)} alt={e.name} />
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
      {loading && <Spinner label="Loading events" />}
      {hasMore && !loading && (
        <div className="center load-more"><button className="btn btn-ghost" onClick={loadMore}>Load more events</button></div>
      )}
    </>
  );
}
