"use client";

import { useQueryClient } from "@tanstack/react-query";
import { getAuth, onIdTokenChanged, signOut, type User as FirebaseUser } from "firebase/auth";
import { useEffect } from "react";

import type { ApiError } from "@/core/api/apiClient";
import { firebaseApp } from "@/core/config/firebase";
import { authApi } from "@/features/authentication/data/authApi";
import type { User } from "@/features/authentication/domain/types";
import { logAuthDiagnostic } from "@/features/authentication/lib/authDiagnostics";
import { setSessionCookie, useAuthStore } from "@/features/authentication/store/authStore";

function buildFallbackProfile(firebaseUser: FirebaseUser): User {
  return {
    id: firebaseUser.uid,
    email: firebaseUser.email ?? "",
    fullName: firebaseUser.displayName || firebaseUser.email?.split("@")[0] || "Explorer",
    isEmailVerified: firebaseUser.emailVerified,
  };
}

function isApiError(error: unknown): error is ApiError {
  return typeof error === "object" && error !== null && "status" in error && "message" in error;
}

/**
 * Mounted once near the root of the app. Firebase restores the signed-in
 * user from IndexedDB asynchronously on page load and emits via onIdTokenChanged.
 * Never logs out the user on transient network, timeout, or 5xx backend errors.
 */
export function AuthStateListener() {
  const setUser = useAuthStore((s) => s.setUser);
  const clearUser = useAuthStore((s) => s.clearUser);
  const setAuthError = useAuthStore((s) => s.setAuthError);
  const setIsHydrated = useAuthStore((s) => s.setIsHydrated);
  const queryClient = useQueryClient();

  useEffect(() => {
    const auth = getAuth(firebaseApp);
    logAuthDiagnostic("auth_listener_initialized");

    const unsubscribe = onIdTokenChanged(
      auth,
      async (firebaseUser) => {
        if (!firebaseUser) {
          logAuthDiagnostic("auth_state_unauthenticated");
          clearUser("unauthenticated", null);
          queryClient.clear();
          setIsHydrated(true);
          return;
        }

        // Preserve session immediately across Next.js routes while syncing profile.
        const rememberMe = useAuthStore.getState().rememberMe;
        setSessionCookie(true, rememberMe);

        const existingUser = useAuthStore.getState().user;
        const provisionalUser =
          existingUser && existingUser.id === firebaseUser.uid
            ? {
                ...existingUser,
                isEmailVerified: firebaseUser.emailVerified || existingUser.isEmailVerified,
              }
            : buildFallbackProfile(firebaseUser);
        setUser(provisionalUser, rememberMe);
        setIsHydrated(true);
        logAuthDiagnostic("auth_state_authenticated", { uid: firebaseUser.uid });

        try {
          const profile = await authApi.getCurrentProfile();
          // Ensure user hasn't signed out while profile fetch was in flight.
          if (auth.currentUser?.uid === firebaseUser.uid) {
            setUser(profile, useAuthStore.getState().rememberMe);
            queryClient.setQueryData(["profile"], profile);
          }
        } catch (firstErr) {
          const apiErr = isApiError(firstErr) ? firstErr : null;

          // Only treat as an expired/rejected session if backend explicitly returns 401.
          if (apiErr?.status === 401) {
            logAuthDiagnostic("auth_profile_401_retrying_token_refresh", {
              uid: firebaseUser.uid,
            });
            try {
              await firebaseUser.getIdToken(true);
              const retriedProfile = await authApi.getCurrentProfile();
              if (auth.currentUser?.uid === firebaseUser.uid) {
                setUser(retriedProfile, useAuthStore.getState().rememberMe);
                queryClient.setQueryData(["profile"], retriedProfile);
              }
              return;
            } catch (retryErr) {
              const retryApiErr = isApiError(retryErr) ? retryErr : null;
              if (retryApiErr?.status === 401) {
                logAuthDiagnostic("auth_session_rejected_signing_out", {
                  uid: firebaseUser.uid,
                });
                await signOut(auth).catch(() => undefined);
                clearUser("unauthenticated", null);
                queryClient.clear();
                return;
              }
            }
          }

          // Network error, timeout, Render cold start, or 5xx: keep Firebase session intact.
          logAuthDiagnostic("auth_profile_sync_transient_error", {
            status: apiErr?.status ?? 0,
          });
        }
      },
      (error) => {
        logAuthDiagnostic("auth_listener_error", {
          message: error.message,
        });
        setAuthError("Unable to verify authentication session. Please retry.");
        setIsHydrated(true);
      }
    );

    return unsubscribe;
  }, [setUser, clearUser, setAuthError, setIsHydrated, queryClient]);

  return null;
}
