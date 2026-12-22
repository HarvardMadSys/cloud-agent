import { sidebarBootScript } from './sidebarPlace';
import { themeBootScript } from './theme';

/**
 * What the root layout inlines into <head>: what this browser remembers and the server cannot know,
 * put on `<html>` before first paint. The Content-Security-Policy allows it by its hash, so it is
 * the same text for every request.
 */
export function bootScript(): string {
  return `${themeBootScript()};${sidebarBootScript()}`;
}
