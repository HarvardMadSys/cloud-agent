'use client';

import Link from 'next/link';
import { useState, type ComponentProps } from 'react';

/**
 * A link that fetches its whole page once the pointer or focus reaches it, so the click does not
 * wait for the server. For links shown in numbers; a single one can take `prefetch` itself.
 */
export function EagerLink(
  props: Omit<ComponentProps<typeof Link>, 'prefetch' | 'onMouseEnter' | 'onFocus'>,
) {
  const [near, setNear] = useState(false);
  return (
    <Link
      {...props}
      prefetch={near || undefined}
      onMouseEnter={() => setNear(true)}
      onFocus={() => setNear(true)}
    />
  );
}
