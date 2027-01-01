import { Event } from "@/types/event";

export type EventSectionType = "all" | "meetups" | "hackathons" | "workshops" | "conferences";

export type EventClassification = "hackathon" | "workshop" | "conference" | "meetup";

function calendarType(event: Event) {
  if (!["meetup", "eventbrite", "dev.events", "gdg", "iit_hyderabad", "hyderabad_communities", "confq", "bits_hyderabad", "foss_united"].includes(event.source?.toLowerCase())) return;
  return event.categories?.find(c => ["Workshop", "Meetup", "Conference"].includes(c));
}

export function isMeetup(event: Event): boolean {
  return calendarType(event) === "Meetup";
}

const HACKATHON_PLATFORMS = new Set(["devpost", "devfolio", "mlh", "unstop"]);

const HACKATHON_REGEX =
  /\b(hackathon|hackathons|hack|hacks|buildathon|codeathon|datathon|game\s*jam|ideathon|challenge|bounty)\b/i;

const WORKSHOP_REGEX =
  /\b(workshop|workshops|bootcamp|bootcamps|masterclass|masterclasses|hands-on|hands on|training|tutorial|tutorials|webinar|webinars|deep dive|lab|labs|coding camp|study jam|tech talk|lecture|course)\b/i;

/**
 * Checks if an event is classified as a hackathon.
 */
export function isHackathon(event: Event): boolean {
  if (calendarType(event)) return false;
  const src = (event.source || "").toLowerCase().trim();
  if (HACKATHON_PLATFORMS.has(src)) return true;

  const title = (event.title || "").toLowerCase();
  const desc = (event.description || "").toLowerCase();
  const cats = (event.categories || []).map((c) => c.toLowerCase()).join(" ");

  return (
    HACKATHON_REGEX.test(title) ||
    HACKATHON_REGEX.test(cats) ||
    HACKATHON_REGEX.test(desc)
  );
}

/**
 * Checks if an event is classified as a workshop / masterclass / webinar.
 */
export function isWorkshop(event: Event): boolean {
  if (calendarType(event)) return calendarType(event) === "Workshop";
  if (isHackathon(event)) return false;

  const title = (event.title || "").toLowerCase();
  const desc = (event.description || "").toLowerCase();
  const cats = (event.categories || []).map((c) => c.toLowerCase()).join(" ");

  return (
    WORKSHOP_REGEX.test(title) ||
    WORKSHOP_REGEX.test(cats) ||
    WORKSHOP_REGEX.test(desc)
  );
}

/**
 * Checks if an event is classified as a conference / summit / meetup.
 */
export function isConference(event: Event): boolean {
  if (calendarType(event)) return calendarType(event) === "Conference";
  if (isHackathon(event)) return false;
  if (isWorkshop(event)) return false;
  return true;
}

/**
 * Returns the primary classification for display badges.
 */
export function getEventClassification(event: Event): EventClassification {
  if (isMeetup(event)) return "meetup";
  if (isHackathon(event)) return "hackathon";
  if (isWorkshop(event)) return "workshop";
  return "conference";
}
