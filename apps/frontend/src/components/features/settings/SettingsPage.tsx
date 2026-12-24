'use client';

import { useDocumentTitle } from '@/components/DocumentTitle';
import { PageHeader } from '@/components/ui/PageHeader';

export function SettingsPage({
  title,
  headingRef,
  about,
  action,
  children,
}: {
  title: string;
  /** For a page that gives its heading focus, as once a failed read is retried. */
  headingRef?: React.Ref<HTMLHeadingElement>;
  /** What the (i) beside the title opens. */
  about?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  useDocumentTitle(title);
  return (
    <section className="mx-auto w-full max-w-3xl px-4 py-8 sm:px-8 sm:py-12 lg:py-16">
      <PageHeader title={title} titleRef={headingRef} about={about} actions={action} />
      {children}
    </section>
  );
}
