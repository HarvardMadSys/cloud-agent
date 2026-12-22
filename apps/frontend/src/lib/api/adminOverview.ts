import type { AdminAuditLogEntry } from './admin';
import type { AdminUsageAggregate, AdminUsageBreakdown } from './adminUsage';
import { getJson } from './request';

export interface AdminOverview {
  pending_applications: { count: number; oldest_submitted_at: string | null };
  /** Turns created in the window that have failed so far. */
  failed_turns: { count: number; since: string; until: string };
  sensitive_events: AdminAuditLogEntry[];
}

export function getAdminOverview(signal?: AbortSignal): Promise<AdminOverview> {
  return getJson('/admin/agent/overview', signal);
}

export interface AdminOverviewTopUsers {
  since: string;
  until: string;
  summary: AdminUsageAggregate;
  by_user: AdminUsageBreakdown;
}

export function getAdminOverviewTopUsers(signal?: AbortSignal): Promise<AdminOverviewTopUsers> {
  return getJson('/admin/agent/overview/top-users', signal);
}

/** `warning` may be intended; `failed` is a risk to fix. */
export type SecurityCheckStatus = 'passed' | 'warning' | 'failed';

export interface SignupSecurityCheck {
  id: 'signup';
  status: SecurityCheckStatus;
  signup_open: boolean;
  approval: 'manual' | 'domains';
  signup_domains: number;
  /** The sign-in provider is offered and approves the accounts it creates at once. */
  provider_approves: boolean;
}

export interface CaptchaSecurityCheck {
  id: 'captcha';
  status: SecurityCheckStatus;
  signup_open: boolean;
  configured: boolean;
  site_key_set: boolean;
}

export interface SettingSecurityCheck {
  id: 'alert_webhook' | 'status_page';
  status: SecurityCheckStatus;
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

export interface AdminSecurityChecks {
  generated_at: string;
  checks: SecurityCheck[];
}

export function getSecurityChecks(signal?: AbortSignal): Promise<AdminSecurityChecks> {
  return getJson('/admin/agent/overview/security-checks', signal);
}
