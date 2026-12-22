import { z } from "zod";

export const FULL_NAME_MIN_LEN = 2;
export const FULL_NAME_MAX_LEN = 60;
export const PASSWORD_MIN_LEN = 8;
export const PASSWORD_MAX_LEN = 128;

const UNICODE_LETTER_RE = /\p{L}/u;
const ALLOWED_NAME_CHAR_RE = /^[\p{L}\s'\u2019-]+$/u;
const EMAIL_LOCAL_RE = /^[a-z0-9._+-]{1,64}$/;
const EMAIL_LABEL_RE = /^[a-z0-9-]{1,63}$/;
const EMAIL_TLD_RE = /^[a-z]{2,24}$/;
const ASCII_LETTER_RE = /[a-z]/;

export function normalizeFullName(raw: string): string {
  return raw.trim().replace(/\s+/g, " ");
}

export function validateFullNameValue(raw: string): string | null {
  if (/[\r\n\t]/.test(raw)) {
    return "Full name cannot contain line breaks or tabs.";
  }
  const normalized = normalizeFullName(raw);
  if (!normalized) {
    return "Full name is required.";
  }
  if (normalized.length < FULL_NAME_MIN_LEN) {
    return `Full name must be at least ${FULL_NAME_MIN_LEN} characters.`;
  }
  if (normalized.length > FULL_NAME_MAX_LEN) {
    return `Full name must be ${FULL_NAME_MAX_LEN} characters or fewer.`;
  }
  if (!ALLOWED_NAME_CHAR_RE.test(normalized)) {
    return "Full name may only contain letters, spaces, hyphens, and apostrophes.";
  }
  if (!UNICODE_LETTER_RE.test(normalized)) {
    return "Full name must contain alphabetic characters.";
  }
  if (/^[-'\u2019]|[-'\u2019]$/.test(normalized)) {
    return "Full name must start and end with a letter.";
  }
  return null;
}

export function normalizeEmailValue(raw: string): string {
  return raw.toLowerCase();
}

export function validateEmailValue(raw: string): string | null {
  if (!raw) {
    return "Email address is required.";
  }
  if (/\s/.test(raw)) {
    return "Email address cannot contain spaces.";
  }
  const normalized = normalizeEmailValue(raw);
  if (normalized.length > 254) {
    return "Enter a valid email address.";
  }
  const parts = normalized.split("@");
  if (parts.length !== 2) {
    return "Enter a valid email address.";
  }
  const local = parts[0];
  const domain = parts[1];
  if (
    !local ||
    !domain ||
    !EMAIL_LOCAL_RE.test(local) ||
    local.startsWith(".") ||
    local.endsWith(".") ||
    local.includes("..") ||
    !ASCII_LETTER_RE.test(local)
  ) {
    return "Enter a valid email address.";
  }
  if (domain.startsWith(".") || domain.endsWith(".") || domain.includes("..")) {
    return "Enter a valid email address.";
  }
  const labels = domain.split(".");
  if (labels.length < 2) {
    return "Enter a valid email address.";
  }
  for (const label of labels) {
    if (!EMAIL_LABEL_RE.test(label) || label.startsWith("-") || label.endsWith("-")) {
      return "Enter a valid email address.";
    }
  }
  const tld = labels[labels.length - 1];
  const registrableLabel = labels[labels.length - 2];
  if (!tld || !registrableLabel || !EMAIL_TLD_RE.test(tld) || !ASCII_LETTER_RE.test(registrableLabel)) {
    return "Enter a valid email address.";
  }
  return null;
}

export const fullNameSchema = z
  .string()
  .superRefine((value, ctx) => {
    const error = validateFullNameValue(value);
    if (error) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, message: error });
    }
  })
  .transform(normalizeFullName);

export const registrationEmailSchema = z
  .string()
  .superRefine((value, ctx) => {
    const error = validateEmailValue(value);
    if (error) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, message: error });
    }
  })
  .transform(normalizeEmailValue);

export interface PasswordRequirementCheck {
  minLength: boolean;
  maxLength: boolean;
  hasUppercase: boolean;
  hasLowercase: boolean;
  hasNumber: boolean;
  hasSpecial: boolean;
}

export interface PasswordStrengthInfo {
  score: 0 | 1 | 2 | 3 | 4;
  label: "Too short" | "Weak" | "Fair" | "Good" | "Strong";
  checks: PasswordRequirementCheck;
}

export function evaluatePasswordStrength(password: string): PasswordStrengthInfo {
  const checks: PasswordRequirementCheck = {
    minLength: password.length >= PASSWORD_MIN_LEN,
    maxLength: password.length <= PASSWORD_MAX_LEN,
    hasUppercase: /[A-Z]/.test(password),
    hasLowercase: /[a-z]/.test(password),
    hasNumber: /[0-9]/.test(password),
    hasSpecial: /[^A-Za-z0-9\s]/.test(password),
  };

  if (!password) {
    return { score: 0, label: "Too short", checks };
  }

  const ruleHits = [
    checks.minLength,
    checks.hasUppercase,
    checks.hasLowercase,
    checks.hasNumber,
    checks.hasSpecial,
  ].filter(Boolean).length;

  if (!checks.minLength || ruleHits <= 2) {
    return { score: 1, label: "Weak", checks };
  }
  if (ruleHits <= 3) {
    return { score: 2, label: "Fair", checks };
  }
  if (ruleHits === 4) {
    return { score: 3, label: "Good", checks };
  }
  return { score: 4, label: "Strong", checks };
}

export const loginSchema = z.object({
  email: z
    .string()
    .trim()
    .min(1, "Email is required")
    .email("Enter a valid email address")
    .transform((v) => v.toLowerCase()),
  password: z.string().min(1, "Password is required"),
  rememberMe: z.boolean().optional(),
});
export type LoginFormValues = z.infer<typeof loginSchema>;

export const signupSchema = z
  .object({
    fullName: fullNameSchema,
    email: registrationEmailSchema,
    password: z
      .string()
      .min(PASSWORD_MIN_LEN, `Use at least ${PASSWORD_MIN_LEN} characters`)
      .max(PASSWORD_MAX_LEN, `Password must be ${PASSWORD_MAX_LEN} characters or fewer`)
      .regex(/[A-Z]/, "Include at least one uppercase letter")
      .regex(/[a-z]/, "Include at least one lowercase letter")
      .regex(/[0-9]/, "Include at least one number")
      .regex(/[^A-Za-z0-9\s]/, "Include at least one special character"),
    confirmPassword: z.string().min(1, "Please confirm your password"),
    termsAccepted: z.boolean().refine((val) => val === true, {
      message: "Please accept the Terms and Conditions to continue.",
    }),
  })
  .refine((data) => data.password === data.confirmPassword, {
    message: "Passwords do not match",
    path: ["confirmPassword"],
  });
export type SignupFormValues = z.infer<typeof signupSchema>;

export const forgotPasswordSchema = z.object({
  email: z
    .string()
    .trim()
    .min(1, "Email is required")
    .email("Enter a valid email address")
    .transform((v) => v.toLowerCase()),
});
export type ForgotPasswordFormValues = z.infer<typeof forgotPasswordSchema>;
