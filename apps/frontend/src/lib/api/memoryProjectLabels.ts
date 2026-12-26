const labels = new Map<string, string>();

export function recordNamedMemoryProject(key: string, name: string): void {
  labels.set(key, name);
}

export function memoryProjectLabel(scope: string): string {
  return labels.get(scope) ?? scope;
}
