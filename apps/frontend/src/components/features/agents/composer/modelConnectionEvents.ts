/** Fired in this tab, and stored for other tabs, without sharing keys or model data. */
export const MODEL_CONNECTIONS_CHANGED = 'agents.model-connections.changed';

export function announceModelConnectionsChanged() {
  window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED));
  try {
    localStorage.setItem(MODEL_CONNECTIONS_CHANGED, crypto.randomUUID());
  } catch {
    // Same-tab updates still work when browser storage is unavailable.
  }
}

/** Calls `listener` when a model connection changes in any tab, until the returned function is. */
export function onModelConnectionsChanged(listener: () => void): () => void {
  const storage = (event: StorageEvent) => {
    if (event.key === MODEL_CONNECTIONS_CHANGED) listener();
  };
  window.addEventListener(MODEL_CONNECTIONS_CHANGED, listener);
  window.addEventListener('storage', storage);
  return () => {
    window.removeEventListener(MODEL_CONNECTIONS_CHANGED, listener);
    window.removeEventListener('storage', storage);
  };
}
