import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

import type { User } from "@/features/authentication/domain/types";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated" | "error";

/**
 * Presence-only cookie (no token material — Firebase's own SDK persistence
 * in IndexedDB is the real session store) so Next.js `middleware.ts` can
 * decide whether to allow protected route navigation.
 */
export function setSessionCookie(present: boolean, persistent = true) {
  if (typeof document === "undefined") return;
  if (!present) {
    document.cookie = "smarttrip-session=; path=/; max-age=0; samesite=lax";
    return;
  }
  document.cookie = persistent
    ? "smarttrip-session=1; path=/; max-age=2592000; samesite=lax"
    : "smarttrip-session=1; path=/; samesite=lax";
}

interface AuthState {
  user: User | null;
  status: AuthStatus;
  authError: string | null;
  isHydrated: boolean;
  rememberMe: boolean;
  setUser: (user: User, rememberMe?: boolean) => void;
  clearUser: (nextStatus?: "unauthenticated" | "error", errorMessage?: string | null) => void;
  setAuthError: (message: string) => void;
  setRememberMe: (value: boolean) => void;
  setIsHydrated: (value: boolean) => void;
}

/**
 * Mirrors Firebase Auth's session state (via AuthStateListener's single root
 * listener) across all pages and layouts without losing session state on
 * transient backend/network errors.
 */
export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      user: null,
      status: "loading",
      authError: null,
      isHydrated: false,
      rememberMe: true,

      setUser: (user, rememberMe) => {
        const persistent = rememberMe ?? get().rememberMe;
        setSessionCookie(true, persistent);
        set({
          user,
          status: "authenticated",
          authError: null,
          rememberMe: persistent,
        });
      },

      clearUser: (nextStatus = "unauthenticated", errorMessage = null) => {
        setSessionCookie(false);
        set({
          user: null,
          status: nextStatus,
          authError: errorMessage,
        });
      },

      setAuthError: (message) =>
        set({
          status: "error",
          authError: message,
        }),

      setRememberMe: (value) => set({ rememberMe: value }),

      setIsHydrated: (value) => set({ isHydrated: value }),
    }),
    {
      name: "smarttrip-auth",
      storage: createJSONStorage(() => localStorage),
      partialize: (state) => ({
        user: state.user,
        rememberMe: state.rememberMe,
      }),
      onRehydrateStorage: () => (state) => {
        // Keep middleware cookie aligned when a cached user exists on boot;
        // AuthStateListener will confirm with Firebase IndexedDB immediately.
        if (state?.user) {
          setSessionCookie(true, state.rememberMe);
        }
      },
    }
  )
);
