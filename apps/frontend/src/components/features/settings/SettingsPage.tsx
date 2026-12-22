'use client';

import { useDocumentTitle } from '@/components/DocumentTitle';
import { PageHeader } from '@/components/ui/PageHeader';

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
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  useDocumentTitle(title);
  return (
    <section className="mx-auto w-full max-w-3xl px-4 py-8 sm:px-8 sm:py-12 lg:py-16">
      <PageHeader title={title} titleRef={headingRef} description={description} actions={action} />
      {children}
    </section>
  );
}
