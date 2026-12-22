import type { AdminAuditLogEntry } from './admin';
import type { AdminUsageAggregate, AdminUsageBreakdown } from './adminUsage';
import { getJson } from './request';

/** What the admin Overview reads in one request; its other cards read their own pages' routes. */
export interface AdminOverview {
  generated_at: string;
  /** Applications waiting for review, as the Users page's Waiting view counts them. */
  pending_applications: { count: number; oldest_submitted_at: string | null };
  /** Turns created in the window that have failed so far. */
  failed_turns: { count: number; since: string; until: string };
  /** The latest sensitive actions people took, newest first, as the Audit log reads them. */
  sensitive_events: AdminAuditLogEntry[];
}

export function getAdminOverview(signal?: AbortSignal): Promise<AdminOverview> {
  return getJson('/admin/agent/overview', signal);
}

/**
 * The accounts with the most reported tokens over the last 7 days, as the
 * Usage page counts and ranks them. The window ends when the server read it.
 */
export interface AdminOverviewTopUsers {
  since: string;
  until: string;
  generated_at: string;
  /** Every turn created in the window, as the Usage page's summary counts it. */
  summary: AdminUsageAggregate;
  /** The first accounts of the Usage page's ranking by user. */
  by_user: AdminUsageBreakdown;
}

export function getAdminOverviewTopUsers(signal?: AbortSignal): Promise<AdminOverviewTopUsers> {
  return getJson('/admin/agent/overview/top-users', signal);
}

/**
 * `passed`: nothing to do. `warning`: worth a look, and may be intended.
 * `failed`: a risk to fix.
 */
export type SecurityCheckStatus = 'passed' | 'warning' | 'failed';

/** Public sign-up, and who gets agent use without an administrator's approval. */
export interface SignupSecurityCheck {
  id: 'signup';
  status: SecurityCheckStatus;
  signup_open: boolean;
  approval: 'manual' | 'domains';
  /** How many domains the signup domain list holds. */
  signup_domains: number;
  /** The sign-in provider is offered and approves the accounts it creates at once. */
  provider_approves: boolean;
}

/** Whether sign-up forms check a captcha while sign-up is open. */
export interface CaptchaSecurityCheck {
  id: 'captcha';
  status: SecurityCheckStatus;
  signup_open: boolean;
  /** A Turnstile secret key is saved, so sign-up and phone codes check a captcha. */
  configured: boolean;
  /** A Turnstile site key is saved, so the forms can show the captcha. */
  site_key_set: boolean;
}

/** Whether a setting the deployment should have is set. */
export interface SettingSecurityCheck {
  id: 'alert_webhook' | 'status_page';
  status: SecurityCheckStatus;
  /** The setting's key in Admin → Settings. */
  setting: string;
  configured: boolean;
}

/** Audit log entries written with the shared `ADMIN_TOKEN` since `since`. */
export interface AdminTokenSecurityCheck {
  id: 'admin_token_use';
  status: SecurityCheckStatus;
  token_set: boolean;
  actions: number;
  latest_at: string | null;
  since: string;
}

/** Credentials shorter than the minimum length, by environment variable name. */
export interface WeakCredentialsSecurityCheck {
  id: 'weak_credentials';
  status: SecurityCheckStatus;
  credentials: string[];
  minimum_bytes: number;
}

export type SecurityCheck =
  | SignupSecurityCheck
  | CaptchaSecurityCheck
  | SettingSecurityCheck
  | AdminTokenSecurityCheck
  | WeakCredentialsSecurityCheck;

/** The Overview's security checklist, in the order it lists the checks. */
export interface AdminSecurityChecks {
  generated_at: string;
  checks: SecurityCheck[];
}

export function getSecurityChecks(signal?: AbortSignal): Promise<AdminSecurityChecks> {
  return getJson('/admin/agent/overview/security-checks', signal);
}
