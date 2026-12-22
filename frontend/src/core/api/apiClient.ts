import axios, { AxiosError, type AxiosInstance, type InternalAxiosRequestConfig } from "axios";
import { getAuth, signOut } from "firebase/auth";

import { firebaseApp } from "@/core/config/firebase";
import { logAuthDiagnostic } from "@/features/authentication/lib/authDiagnostics";
import { useAuthStore } from "@/features/authentication/store/authStore";

/**
 * Normalized error shape every API call rejects with, so UI code never has
 * to reach into Axios/response internals.
 */
export interface ApiError {
  status: number;
  message: string;
  fieldErrors?: Record<string, string[]>;
}

const BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000/api/v1";

/**
 * Resolve backend asset/proxy URLs (such as `/api/v1/places/photo?ref=...`)
 * against the configured API backend origin so `<img src=...>` hits the backend
 * even when the Next.js frontend is hosted on a separate origin (e.g. Vercel).
 */
export function resolveBackendAssetUrl(url?: string | null): string | null {
  if (!url) return null;
  if (url.startsWith("http://") || url.startsWith("https://") || url.startsWith("data:")) {
    return url;
  }
  if (url.startsWith("/")) {
    try {
      return `${new URL(BASE_URL).origin}${url}`;
    } catch {
      return url;
    }
  }
  return url;
}

// LLM itinerary generation + place verification can take 20-90 seconds
// (especially on Render cold starts). Keep timeout generous and do NOT retry
// non-idempotent POST /trips/generate requests automatically.
const REQUEST_TIMEOUT_MS = 120_000; // 120 seconds

export const apiClient: AxiosInstance = axios.create({
  baseURL: BASE_URL,
  timeout: REQUEST_TIMEOUT_MS,
  headers: { "Content-Type": "application/json" },
});

// --- Request interceptor: attach a fresh Firebase ID token ---
// `getIdToken()` returns the cached token and transparently refreshes it
// in the background before it expires — there is no manual refresh/retry
// dance to implement here, unlike a hand-rolled JWT setup.
apiClient.interceptors.request.use(async (config) => {
  const firebaseAuth = getAuth(firebaseApp);
  await firebaseAuth.authStateReady();
  const currentUser = firebaseAuth.currentUser;
  if (currentUser) {
    try {
      const token = await currentUser.getIdToken();
      config.headers.Authorization = `Bearer ${token}`;
    } catch {
      logAuthDiagnostic("token_retrieval_failed", { url: config.url ?? "unknown" });
    }
  }
  return config;
});

interface RetryableConfig extends InternalAxiosRequestConfig {
  _retryCount?: number;
  _retriedAuth?: boolean;
}

// --- Response interceptor: normalize errors ---
// IMPORTANT: We do NOT retry failed requests here.
//
// Rationale for removing automatic retries on POST /trips/generate:
//   - LLM generation requests are expensive (they consume Groq free-tier
//     tokens). An automatic retry after a timeout or network blip would
//     send a duplicate request while the first request might still be
//     running on the server.
//   - This leads to multiple simultaneous Groq requests for the same user
//     action, rapidly exhausting the free-tier token-per-minute limit and
//     causing cascading 429 errors.
//   - React Query's useMutation does NOT automatically retry mutations,
//     which is the correct behaviour for non-idempotent operations.
//   - If a retry is desired, the user can re-click the Generate button
//     (which is disabled while the request is in-flight via isPending).
//
// The previous MAX_RETRIES=2 logic has been removed entirely.
interface FastApiValidationIssue {
  loc?: Array<string | number>;
  msg?: string;
}

function formatFastApiDetail(
  detail: string | Record<string, string[]> | FastApiValidationIssue[] | undefined,
  fallback: string
): { message: string; fieldErrors?: Record<string, string[]> } {
  if (typeof detail === "string" && detail.trim()) {
    return { message: detail };
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const fieldErrors: Record<string, string[]> = {};
    const messages: string[] = [];
    for (const issue of detail) {
      const cleaned = (issue.msg ?? "").replace(/^Value error,\s*/i, "").trim();
      if (!cleaned) continue;
      messages.push(cleaned);
      const lastLoc = issue.loc?.[issue.loc.length - 1];
      if (typeof lastLoc === "string") {
        fieldErrors[lastLoc] = [...(fieldErrors[lastLoc] ?? []), cleaned];
      }
    }
    return {
      message: messages[0] ?? fallback,
      fieldErrors: Object.keys(fieldErrors).length > 0 ? fieldErrors : undefined,
    };
  }
  if (typeof detail === "object" && detail !== null) {
    return { message: fallback, fieldErrors: detail as Record<string, string[]> };
  }
  return { message: fallback };
}

apiClient.interceptors.response.use(
  (response) => response,
  async (
    error: AxiosError<{ detail?: string | Record<string, string[]> | FastApiValidationIssue[] }>
  ) => {
    const originalConfig = error.config as RetryableConfig | undefined;
    const status = error.response?.status ?? 0;

    if (status === 401 && originalConfig && !originalConfig._retriedAuth) {
      const firebaseAuth = getAuth(firebaseApp);
      const currentUser = firebaseAuth.currentUser;
      if (currentUser) {
        originalConfig._retriedAuth = true;
        logAuthDiagnostic("api_401_attempting_token_refresh", {
          url: originalConfig.url ?? "unknown",
        });
        try {
          const freshToken = await currentUser.getIdToken(true);
          originalConfig.headers.Authorization = `Bearer ${freshToken}`;
          return await apiClient.request(originalConfig);
        } catch (refreshError) {
          logAuthDiagnostic("api_401_token_refresh_failed", {
            url: originalConfig.url ?? "unknown",
          });
          // Only sign out if Firebase itself rejects refreshing the session token,
          // never for transient network/5xx errors on downstream endpoints.
          const retryStatus =
            typeof refreshError === "object" &&
            refreshError !== null &&
            "response" in refreshError
              ? ((refreshError as AxiosError).response?.status ?? 0)
              : 0;
          if (retryStatus === 401 || !retryStatus) {
            const errorCode =
              typeof refreshError === "object" &&
              refreshError !== null &&
              "code" in refreshError
                ? String((refreshError as { code?: unknown }).code ?? "")
                : "";
            if (
              retryStatus === 401 ||
              errorCode.includes("user-disabled") ||
              errorCode.includes("user-token-expired") ||
              errorCode.includes("invalid-user-token")
            ) {
              await signOut(firebaseAuth).catch(() => undefined);
              useAuthStore.getState().clearUser("unauthenticated", null);
            }
          }
        }
      } else {
        logAuthDiagnostic("api_401_no_firebase_user", {
          url: originalConfig.url ?? "unknown",
        });
      }
    } else if (status === 403) {
      logAuthDiagnostic("api_403_forbidden", {
        url: originalConfig?.url ?? "unknown",
      });
    }

    const fallbackMessage =
      error.code === "ECONNABORTED" || error.message?.includes("timeout")
        ? "The request timed out. The AI is taking longer than expected — please try again."
        : "Something went wrong. Please try again.";
    const parsed = formatFastApiDetail(error.response?.data?.detail, fallbackMessage);
    const normalized: ApiError = {
      status,
      message: parsed.message,
      fieldErrors: parsed.fieldErrors,
    };

    if (process.env.NODE_ENV !== "production") {
      // eslint-disable-next-line no-console
      console.error("[API Error]", normalized, error);
    }

    return Promise.reject(normalized);
  }
);
