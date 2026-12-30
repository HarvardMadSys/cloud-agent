'use client';

import { useDocumentTitle } from './DocumentTitle';
import { PageHeader } from '@/components/ui/PageHeader';
import { BarTitle, PhoneBar } from '@/components/ui/phoneBar';
import { usePhone } from '@/lib/phoneScreen';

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
  /** A `PageAction`. */
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  useDocumentTitle(title);
  const phone = usePhone();
  return (
    <section className="mx-auto w-full max-w-3xl px-4 py-8 sm:px-8 sm:py-12 lg:py-16 phone:px-4 phone:pb-10 phone:pt-0">
      {phone ? (
        <PhoneBar>
          <BarTitle title={title} titleRef={headingRef} about={about}>
            {action}
          </BarTitle>
        </PhoneBar>
      ) : (
        <PageHeader title={title} titleRef={headingRef} about={about} actions={action} />
      )}
      {children}
    </section>
  );
}
