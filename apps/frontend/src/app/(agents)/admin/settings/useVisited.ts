import { useState } from 'react';

/**
 * Whether a tab has been shown. Its content is mounted, and read, on the first visit and kept
 * afterwards, so switching tabs asks nothing again and loses no edit.
 */
export function useVisited(selected: boolean): boolean {
  const [visited, setVisited] = useState(selected);
  if (selected && !visited) setVisited(true);
  return visited || selected;
}
