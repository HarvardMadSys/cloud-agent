export function trackedRequest(trackRequest: DatabaseAccessProps['trackRequest']) {
  const controller = new AbortController();
  return { controller, release: trackRequest(controller) };
}

export interface DatabaseAccessProps {
  trackRequest: (controller: AbortController) => () => void;
  onDenied: () => void;
}
