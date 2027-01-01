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

// The Devpost directory supplies calendar dates, without a time or time zone.
export function submissionPeriod(event: Event, compact = false) {
  if (event.source?.toLowerCase() !== "devpost" || !event.end_date) return null;
  const start = new Date(event.start_date || event.date_time);
  const end = new Date(event.end_date);
  if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime())) return null;
  const format = new Intl.DateTimeFormat("en-US", {
    timeZone: "UTC", month: "short", day: "numeric", year: compact ? undefined : "numeric",
  });
  return format.format(start) + " – " + format.format(end);
}

export function calendarDates(event: Event) {
  if (event.source !== "dev.events" || !event.end_date) return null;
  const format = new Intl.DateTimeFormat("en-US", {
    timeZone: event.city === "Hyderabad" ? "Asia/Kolkata" : "UTC",
    month: "short", day: "numeric", year: "numeric",
  });
  const first = format.format(new Date(event.date_time));
  const last = format.format(new Date(event.end_date));
  return first === last ? first : first + " – " + last;
}
