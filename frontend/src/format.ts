export const money = (value: string | number) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(Number(value));

// Event times are stored as entered (venue-local); show them as-is.
export const eventDate = (iso: string) =>
  new Date(iso).toLocaleString("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });

// The API sends naive UTC timestamps (no "Z") for expiry and check-in times.
export const utc = (iso: string) => new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + "Z");

export const percent = (ratio: number) => `${Math.round(ratio * 100)}%`;
