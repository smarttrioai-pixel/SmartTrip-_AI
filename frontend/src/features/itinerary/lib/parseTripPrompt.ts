import type { GenerateItineraryPayload } from "@/features/itinerary/domain/types";

const WORD_NUMBERS: Record<string, number> = {
  one: 1,
  two: 2,
  three: 3,
  four: 4,
  five: 5,
  six: 6,
  seven: 7,
  eight: 8,
  nine: 9,
  ten: 10,
};

const INTEREST_KEYWORDS = [
  "history",
  "historical",
  "culture",
  "cultural",
  "temple",
  "museum",
  "museums",
  "beach",
  "beaches",
  "nature",
  "wildlife",
  "adventure",
  "food",
  "shopping",
  "photography",
  "viewpoint",
  "heritage",
  "relaxed",
  "budget",
];

export interface ParsedTripPrompt {
  hasExplicitPlanIntent: boolean;
  destination: string | null;
  durationDays: number;
  startDate: string;
  endDate: string;
  budget: number;
  currency: string;
  travelStyle: "relaxed" | "adventure" | "luxury" | "budget" | "balanced";
  transport: "any" | "flight" | "train" | "bus" | "car";
  interests: string[];
  numTravelers: number;
  accommodationPreference?: string;
}

function toIsoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function buildDefaultDates(durationDays: number): { startDate: string; endDate: string } {
  const start = new Date();
  start.setDate(start.getDate() + 1);
  const end = new Date(start);
  end.setDate(start.getDate() + Math.max(0, durationDays - 1));
  return {
    startDate: toIsoDate(start),
    endDate: toIsoDate(end),
  };
}

export function extractDestinationFromPrompt(message: string): string | null {
  const clean = message.trim();
  // Match "... to <Destination> (for/at/with/in/on/during/from/under/budget)"
  const toMatch = clean.match(
    /\b(?:trip|itinerary|vacation|holiday|visit|travel|going|go|plan|tour)\s+(?:to|for|in)\s+([A-Za-z][A-Za-z\s'-]{1,40}?)(?=\s+(?:at\s+a|with|for|on|from|under|in\b|budget|relaxed|adventure|luxury|using|by\b)|[.,!?]|$)/i
  );
  if (toMatch?.[1]) {
    const candidate = toMatch[1].trim();
    if (candidate.length >= 2 && !/^(a|the|my|our|weekend|day|days)$/i.test(candidate)) {
      return candidate.replace(/\b\w/g, (c) => c.toUpperCase());
    }
  }

  // Match "Vizag 3-day itinerary" or "Visakhapatnam trip"
  const leadMatch = clean.match(
    /^([A-Za-z][A-Za-z\s'-]{1,35}?)\s+(?:\d+[-\s]?days?|trip|itinerary|tour|vacation)\b/i
  );
  if (leadMatch?.[1]) {
    const cand = leadMatch[1].replace(/^(plan|create|build|make|generate)\s+/i, "").trim();
    if (cand.length >= 2 && !/^(a|the|my|our)$/i.test(cand)) {
      return cand.replace(/\b\w/g, (c) => c.toUpperCase());
    }
  }
  return null;
}

export function parseTripPrompt(
  message: string,
  fallbackConfig?: Partial<GenerateItineraryPayload>
): ParsedTripPrompt {
  const low = message.toLowerCase();

  // Duration days
  let durationDays = 3;
  const digitDays = low.match(/(\d{1,2})\s*[-\s]?(?:day|days|night|nights)\b/);
  if (digitDays?.[1]) {
    durationDays = Math.min(10, Math.max(1, parseInt(digitDays[1], 10)));
  } else {
    for (const [word, val] of Object.entries(WORD_NUMBERS)) {
      if (new RegExp(`\\b${word}\\s*[-\\s]?(?:day|days)\\b`, "i").test(low)) {
        durationDays = val;
        break;
      }
    }
    if (/\bweekend\b/i.test(low)) durationDays = 2;
  }

  // Destination
  const destination = extractDestinationFromPrompt(message) ?? fallbackConfig?.destination ?? null;

  // Dates
  let { startDate, endDate } = buildDefaultDates(durationDays);
  if (fallbackConfig?.startDate && fallbackConfig?.endDate && !digitDays) {
    startDate = fallbackConfig.startDate;
    endDate = fallbackConfig.endDate;
  }

  // Travel style
  let travelStyle: ParsedTripPrompt["travelStyle"] =
    (fallbackConfig?.travelStyle as ParsedTripPrompt["travelStyle"]) || "balanced";
  if (/\brelaxed|slow|leisure|chill\b/i.test(low)) travelStyle = "relaxed";
  else if (/\bbudget|cheap|affordable|inexpensive|low[-\s]?cost\b/i.test(low)) travelStyle = "budget";
  else if (/\bluxury|premium|5[-\s]?star\b/i.test(low)) travelStyle = "luxury";
  else if (/\badventure|trek|hiking|active\b/i.test(low)) travelStyle = "adventure";

  // Currency & Budget
  let currency = fallbackConfig?.currency || "INR";
  if (/\$|\busd\b|\bdollars?\b/i.test(low)) currency = "USD";
  else if (/€|\beur\b|\beuros?\b/i.test(low)) currency = "EUR";
  else if (/£|\bgbp\b|\bpounds?\b/i.test(low)) currency = "GBP";
  else if (/₹|\binr\b|\brupees?\b|\brs\.?\b/i.test(low)) currency = "INR";
  else if (destination && /\b(tokyo|kyoto|paris|london|new york|rome|dubai|singapore|bangkok|bali)\b/i.test(destination)) {
    currency = "USD";
  }

  let budget = fallbackConfig?.budget ?? (currency === "INR" ? durationDays * 3500 : durationDays * 150);
  const budgetNumMatch = message.match(/(?:budget|under|max|around|rs\.?|inr|\$|usd|₹)\s*[:\-]?\s*([\d,]{3,8})/i);
  if (budgetNumMatch?.[1]) {
    const parsedNum = parseInt(budgetNumMatch[1].replace(/,/g, ""), 10);
    if (Number.isFinite(parsedNum) && parsedNum > 0) budget = parsedNum;
  } else if (travelStyle === "budget") {
    budget = currency === "INR" ? durationDays * 3000 : durationDays * 110;
  } else if (travelStyle === "luxury") {
    budget = currency === "INR" ? durationDays * 12000 : durationDays * 450;
  }

  // Transport
  let transport: ParsedTripPrompt["transport"] =
    (fallbackConfig?.transport as ParsedTripPrompt["transport"]) || "any";
  if (/\bflight|fly|plane\b/i.test(low)) transport = "flight";
  else if (/\btrain|rail\b/i.test(low)) transport = "train";
  else if (/\bcar|road trip|drive\b/i.test(low)) transport = "car";
  else if (/\bbus\b/i.test(low)) transport = "bus";

  // Travelers
  let numTravelers = fallbackConfig?.numTravelers ?? 1;
  const travMatch = low.match(/(\d{1,2})\s*(?:people|persons|travelers|travellers|guests|friends|adults)/);
  if (travMatch?.[1]) {
    numTravelers = Math.min(20, Math.max(1, parseInt(travMatch[1], 10)));
  } else if (/\bcouple|2\b/i.test(low)) {
    numTravelers = 2;
  } else if (/\bfamily\b/i.test(low)) {
    numTravelers = 4;
  }

  // Interests
  const detectedInterests = INTEREST_KEYWORDS.filter((kw) => new RegExp(`\\b${kw}\\b`, "i").test(low));
  const interests = Array.from(new Set([...(fallbackConfig?.interests ?? []), ...detectedInterests]));

  // Explicit plan intent
  const hasExplicitPlanIntent =
    Boolean(destination) &&
    /\b(plan|create|build|generate|make|itinerary|trip|visit|weekend|schedule)\b/i.test(low);

  return {
    hasExplicitPlanIntent,
    destination,
    durationDays,
    startDate,
    endDate,
    budget,
    currency,
    travelStyle,
    transport,
    interests,
    numTravelers,
    accommodationPreference: fallbackConfig?.accommodationPreference,
  };
}

export function isItineraryModificationRequest(message: string): boolean {
  const low = message.toLowerCase();
  return /\b(add|remove|delete|replace|swap|change|move|make day|reduce|lower|cheaper|more historical|more relaxed|skip|instead of|substitute|shift)\b/i.test(
    low
  );
}
