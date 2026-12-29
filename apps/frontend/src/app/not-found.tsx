'use client';

import dynamic from 'next/dynamic';

/**
 * Next sends this file with every page, in case the address matches none, so the screen itself is
 * a file of its own. The server draws the screen, so the HTML has it before that file arrives.
 *
 * Give `dynamic` no `loading`. It comes with a Suspense boundary, in which React drops what the
 * server drew as soon as a provider above it changes, as with the reader's language.
 */
const PageNotFound = dynamic(() =>
  import('@/components/PageNotFound').then(
    (module) => module.PageNotFound,
    // What the server drew stays. A failure would put the error screen in its place.
    () => new Promise<never>(() => undefined),
  ),
);

export default function NotFound() {
  return <PageNotFound as="main" />;
}
