/**
 * Safe structured diagnostic logger and redirect utilities for client-side auth.
 * Never logs passwords, ID tokens, or raw personal identifiers.
 */
export function logAuthDiagnostic(
  event: string,
  details?: Record<string, string | number | boolean | null | undefined>
) {
  if (typeof window === "undefined") return;
  const payload = {
    scope: "smarttrip.auth",
    event,
    ts: new Date().toISOString(),
    ...details,
  };
  if (process.env.NODE_ENV !== "production") {
    // eslint-disable-next-line no-console
    console.info("[AuthDiagnostic]", payload);
  }
}

const AUTH_PREFIXES = ["/login", "/signup", "/forgot-password"];

export function getSafeRedirectTarget(raw?: string | null, fallback = "/home"): string {
  if (!raw || typeof raw !== "string") return fallback;
  const trimmed = raw.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//")) return fallback;
  if (AUTH_PREFIXES.some((prefix) => trimmed.startsWith(prefix))) return fallback;
  return trimmed;
}

export function readRedirectTargetFromWindow(fallback = "/home"): string {
  if (typeof window === "undefined") return fallback;
  const params = new URLSearchParams(window.location.search);
  return getSafeRedirectTarget(params.get("redirectTo"), fallback);
}
