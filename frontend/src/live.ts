import { useEffect, useState } from "react";

export interface StockUpdate { type: "stock"; remaining: Record<string, number>; taken_seats: string[] | null }

/** Subscribes to live availability for an event; reconnects with backoff.
 *  Returns whether the connection is currently live. */
export function useLiveStock(eventId: string, onUpdate: (update: StockUpdate) => void): boolean {
  const [connected, setConnected] = useState(false);
  useEffect(() => {
    let socket: WebSocket | null = null;
    let retry = 0;
    let timer: ReturnType<typeof setTimeout>;
    let closed = false;
    const connect = () => {
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      socket = new WebSocket(`${scheme}://${location.host}/api/v1/events/${eventId}/live`);
      socket.onopen = () => { retry = 0; setConnected(true); };
      socket.onmessage = (e) => {
        const message = JSON.parse(e.data);
        if (message.type === "stock") onUpdate(message);
      };
      socket.onclose = () => {
        setConnected(false);
        if (!closed) timer = setTimeout(connect, Math.min(30000, 1000 * 2 ** retry++));
      };
    };
    connect();
    return () => { closed = true; clearTimeout(timer); socket?.close(); };
    // onUpdate is stable (setState-based) in callers
  }, [eventId]);
  return connected;
}
