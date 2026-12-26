import type { ComponentType, ReactNode } from 'react';
import { onDemand } from '@/lib/onDemand';

/**
 * A part of Nimbo that is no part of the page's first load. Until it has come, and when it cannot
 * come, `without` is drawn in its place, which is nothing unless given: a download that fails
 * must cost Nimbo a detail and never the page. The next use of the part asks for it again.
 */
export function aside<P extends object>(
  load: () => Promise<ComponentType<P>>,
  without: (props: P) => ReactNode = () => null,
) {
  return onDemand<P>(load, (props) => without(props));
}
