// Mirrors the backend's password rules, which remain authoritative.
export function validNewPassword(value: string): boolean {
  return (
    value.length >= 8 &&
    value.length <= 1024 &&
    /[A-Z]/.test(value) &&
    /[a-z]/.test(value) &&
    /[0-9]/.test(value)
  );
}
