'use client';

import { useDocumentTitle } from '@/components/DocumentTitle';

export function SettingsPage({
  title,
  description,
  headingRef,
  action,
  children,
}: {
  title: string;
  description: string;
  /** For a page that gives its heading focus, as once a failed read is retried. */
  headingRef?: React.Ref<HTMLHeadingElement>;
  /** The page's one action, beside its heading: Add connection, New team. */
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  // The heading names the page in the tab too.
  useDocumentTitle(title);
  return (
    <section className="mx-auto w-full max-w-3xl px-4 py-8 sm:px-8 sm:py-12 lg:py-16">
      <header className="flex flex-wrap items-end justify-between gap-x-4 gap-y-3">
        <div className="min-w-0 flex-[1_1_20rem]">
          <h1
            ref={headingRef}
            tabIndex={headingRef ? -1 : undefined}
            className="text-[1.75rem] font-semibold leading-tight tracking-[-0.024em] text-foreground focus:outline-none"
          >
            {title}
          </h1>
          <p className="mt-2 max-w-xl text-pretty text-[15px] leading-[1.375rem] text-secondary">
            {description}
          </p>
        </div>
        {action ? <div className="flex flex-wrap items-center gap-2">{action}</div> : null}
      </header>
      {children}
    </section>
  );
}
