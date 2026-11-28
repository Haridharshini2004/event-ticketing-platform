// A fitting stock photo for events whose organizer hasn't uploaded one.
// The category comes from keywords in the event's name and description; the
// event id then picks one photo within it, so an event always gets the same
// photo and neighbouring events rarely share one.
import type { EventItem } from "./types";

interface Category { name: string; count: number; keywords: string[] }

// Order matters: the first category with a matching keyword wins, so the
// specific ones ("food festival", "jazz night") come before generic music.
const CATEGORIES: Category[] = [
  { name: "food", count: 6, keywords: ["food", "truck", "culinary", "cuisine", "dinner", "brunch", "lunch", "chef", "tasting", "biryani", "street food", "wine", "beer", "coffee", "bake", "dessert", "barbecue", "bbq", "feast"] },
  { name: "comedy", count: 3, keywords: ["comedy", "comedian", "stand-up", "standup", "stand up", "laugh", "open mic", "improv", "roast"] },
  { name: "classical", count: 2, keywords: ["carnatic", "classical", "orchestra", "symphony", "philharmonic", "violin", "veena", "sitar", "opera", "chamber", "hindustani", "raga"] },
  { name: "jazz", count: 4, keywords: ["jazz", "blues", "acoustic", "unplugged", "saxophone", "trumpet", "soul", "swing"] },
  { name: "tech", count: 6, keywords: ["tech", "pycon", "python", "conference", "meetup", "hackathon", "summit", "workshop", "developer", "startup", "devops", "cloud", "data", "seminar", "webinar", "talk", "bootcamp", "ai", "ml", "machine learning", "coding", "javascript", "product"] },
  { name: "sports", count: 4, keywords: ["marathon", "cricket", "football", "soccer", "match", "cycling", "cyclothon", "race", "sports", "tournament", "league", "run", "running", "5k", "10k", "kabaddi", "badminton", "tennis", "fitness"] },
  { name: "arts", count: 4, keywords: ["theatre", "theater", "play", "drama", "dance", "ballet", "bharatanatyam", "kathak", "art", "arts", "exhibition", "gallery", "painting", "museum", "poetry", "film", "cinema"] },
  { name: "party", count: 3, keywords: ["holi", "party", "celebration", "new year", "diwali", "carnival", "navratri", "garba", "fest"] },
  { name: "music", count: 8, keywords: ["concert", "music", "live", "festival", "dj", "band", "gig", "edm", "rock", "pop", "tour", "sunburn", "arena", "rap", "hip hop", "indie", "night"] },
];
const GENERAL = { name: "general", count: 4 };

function hash(text: string): number {
  let h = 0;
  for (const ch of text) h = (h * 31 + ch.charCodeAt(0)) | 0;
  return Math.abs(h);
}

const escape = (k: string) => k.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
// Whole words only (plurals allowed): "live" must not match "delivery", nor
// "art" match "start".
const MATCHERS = CATEGORIES.map((c) => ({
  name: c.name,
  pattern: new RegExp(`\\b(?:${c.keywords.map(escape).join("|")})(?:s|es)?\\b`, "i"),
}));

export function categoryFor(event: Pick<EventItem, "name" | "description">): string {
  const text = `${event.name} ${event.description ?? ""}`;
  return MATCHERS.find((m) => m.pattern.test(text))?.name ?? GENERAL.name;
}

export function fallbackPhoto(event: Pick<EventItem, "id" | "name" | "description">): string {
  const name = categoryFor(event);
  const count = CATEGORIES.find((c) => c.name === name)?.count ?? GENERAL.count;
  return `/event-photos/${name}-${(hash(event.id) % count) + 1}.jpg`;
}

/** The organizer's photo if there is one, otherwise a fitting stock photo. */
export const eventPhoto = (event: Pick<EventItem, "id" | "name" | "description" | "image_url">) =>
  event.image_url || fallbackPhoto(event);
