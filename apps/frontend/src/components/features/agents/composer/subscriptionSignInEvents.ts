const listeners = new Set<() => void>();

/** Notify mounted pickers and settings cards that the owner's kept sign-ins changed. */
export function notifyKeptSignInsChanged(): void {
  for (const listener of listeners) listener();
}

/** Subscribe to kept-sign-in updates across components in this tab. */
export function subscribeKeptSignInsChanged(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
