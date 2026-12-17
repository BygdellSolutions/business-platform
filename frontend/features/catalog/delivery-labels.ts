import type { Incoming } from "@/lib/api/types";

/** A delivery's state as people read it, and its badge tone: on its way (blue, like "Incoming" stock), partway (purple), arrived (green), cancelled (grey). */
export const DELIVERY_STATES: Record<Incoming["state"], string> = {
  expected: "Expected",
  partially_received: "Partly received",
  received: "Received",
  cancelled: "Cancelled",
};

export const DELIVERY_TONES: Record<Incoming["state"], string> = {
  expected: "tone-info",
  partially_received: "tone-purple",
  received: "tone-success",
  cancelled: "tone-neutral",
};
