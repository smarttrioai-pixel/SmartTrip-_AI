import { apiClient } from "@/core/api/apiClient";
import type { User } from "@/features/authentication/domain/types";

/** Shape returned by the FastAPI backend's /profile endpoints — snake_case, as-is over the wire. */
interface ProfileDto {
  id: string;
  email: string;
  full_name: string;
  is_email_verified: boolean;
}

interface ValidateRegistrationDto {
  valid: boolean;
  normalized_full_name: string;
  normalized_email: string;
}

export interface ValidateRegistrationResult {
  valid: boolean;
  normalizedFullName: string;
  normalizedEmail: string;
}

function toUser(dto: ProfileDto): User {
  return {
    id: dto.id,
    email: dto.email,
    fullName: dto.full_name,
    isEmailVerified: dto.is_email_verified,
  };
}

export const authApi = {
  /**
   * Server-side pre-validation of registration fields and duplicate email check
   * before calling Firebase createUserWithEmailAndPassword.
   */
  async validateRegistration(payload: {
    fullName: string;
    email: string;
    password: string;
    confirmPassword?: string;
  }): Promise<ValidateRegistrationResult> {
    const body: Record<string, string> = {
      full_name: payload.fullName,
      email: payload.email,
      password: payload.password,
    };
    if (payload.confirmPassword !== undefined) {
      body.confirm_password = payload.confirmPassword;
    }
    const { data } = await apiClient.post<ValidateRegistrationDto>("/auth/validate-registration", body);
    return {
      valid: data.valid,
      normalizedFullName: data.normalized_full_name,
      normalizedEmail: data.normalized_email,
    };
  },

  /**
   * Called once right after Firebase signup/login succeeds. Ensures the
   * Firestore profile doc exists and applies the validated display name.
   */
  async syncProfile(fullName?: string): Promise<User> {
    const { data } = await apiClient.post<ProfileDto>(
      "/profile/sync",
      fullName ? { full_name: fullName } : {}
    );
    return toUser(data);
  },

  async getCurrentProfile(): Promise<User> {
    const { data } = await apiClient.get<ProfileDto>("/profile");
    return toUser(data);
  },
};
