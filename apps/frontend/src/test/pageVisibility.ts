/** Hide or show the page as a browser does, announcing it with `visibilitychange`. */
export function setPageHidden(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  document.dispatchEvent(new Event('visibilitychange'));
}
