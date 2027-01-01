import type { Event } from "@/types/event";
import { useEffect, useState } from "react";

export function isActive(event: Event, now = Date.now()) {
  const start = Date.parse(event.start_date || event.date_time);
  const end = Date.parse(event.end_date || "");
  return Number.isFinite(start) && (Number.isFinite(end) ? end : start) > now;
}

export function useFeedClock() {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const refresh = () => setNow(Date.now());
    const timer = window.setInterval(refresh, 30000);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, []);
  return now;
}
