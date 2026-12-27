/** Whether `id` is among an administrator's: each `publisher.name`, `publisher` or `*`. */
export function isAllowedExtension(id: string, allowed: string[]): boolean {
  const name = id.toLowerCase();
  const names = allowed.map((entry) => entry.toLowerCase());
  return ['*', name, name.split('.')[0]].some((entry) => names.includes(entry));
}
