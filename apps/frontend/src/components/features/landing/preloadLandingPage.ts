/**
 * Signing out at `/` ends on the home page a visitor sees. Its code is downloaded while the
 * service ends the session, not with a signed-in page.
 */
export function preloadLandingPage(): void {
  import('./LandingPage').catch(() => undefined);
}
