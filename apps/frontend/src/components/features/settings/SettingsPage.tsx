'use client';

import { useDocumentTitle } from '@/components/DocumentTitle';

export function SettingsPage({
  title,
  description,
  headingRef,
  children,
}: {
  title: string;
  description: string;
  /** For a page that gives its heading focus, as once a failed read is retried. */
  headingRef?: React.Ref<HTMLHeadingElement>;
  children: React.ReactNode;
}) {
  // The heading names the page in the tab too.
  useDocumentTitle(title);
  return (
    <section className="mx-auto w-full max-w-5xl px-5 py-6 sm:px-8 sm:py-8 lg:px-12 lg:py-10">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-5">
        <div>
          <h1
            ref={headingRef}
            tabIndex={headingRef ? -1 : undefined}
            className="text-2xl font-semibold tracking-[-0.02em] text-foreground focus:outline-none"
          >
            {title}
          </h1>
          <p className="mt-1.5 max-w-2xl text-sm leading-6 text-secondary">{description}</p>
        </div>
      </header>
      {children}
    </section>
  );
}
