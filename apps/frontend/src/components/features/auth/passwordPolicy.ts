import { Refusal } from '@/lib/utils/errors';

// Mirrors the backend's password rules, which remain authoritative.
function valid(password: string): boolean {
  return (
    password.length >= 8 &&
    password.length <= 1024 &&
    /[A-Z]/.test(password) &&
    /[a-z]/.test(password) &&
    /[0-9]/.test(password)
  );
}

/** Refuses a new password the server would, or one typed two ways, before it is sent. */
export function checkNewPassword(password: string, confirm: string): void {
  if (!valid(password)) throw new Refusal('account.passwordRules');
  if (password !== confirm) throw new Refusal('account.passwordMismatch');
}
