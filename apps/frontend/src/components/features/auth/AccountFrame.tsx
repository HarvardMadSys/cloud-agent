'use client';
import '@/lib/i18n/dictionaries/accounts';
import type { ReactNode } from 'react';
import Link from 'next/link';
import { useDocumentTitle } from '@/components/ui/DocumentTitle';
import { useT } from '@/components/providers/LocaleProvider';
import { PublicPageFrame } from '@/components/PublicPageFrame';
import { ErrorIcon } from '@/components/ui/ErrorText';

export function AccountFrame({
  title,
  description,
  steps,
  children,
}: {
  title: string;
  description?: string;
  /** Where this page sits in a longer flow, shown above the title. */
  steps?: ReactNode;
  children: ReactNode;
}) {
  useDocumentTitle(title);
  return (
    <PublicPageFrame>
      <main className="mx-auto w-full flex-1 px-[18px] pb-16 flex max-w-[420px] flex-col justify-center pt-6">
        <section aria-labelledby="account-heading" className="account-form">
          {steps}
          <h2
            id="account-heading"
            className="text-[28px] font-semibold leading-tight tracking-[-0.03em] text-foreground"
          >
            {title}
          </h2>
          {description && (
            <p className="mt-2 text-[14.5px] leading-6 text-secondary">{description}</p>
          )}
          <div className="mt-7 space-y-5">{children}</div>
        </section>
      </main>
    </PublicPageFrame>
  );
}

export function AccountSteps({ steps, current }: { steps: string[]; current: number }) {
  return (
    <ol className="mb-5 flex flex-wrap items-center gap-2 text-xs text-secondary">
      {steps.map((step, index) => (
        <li
          key={step}
          aria-current={index === current ? 'step' : undefined}
          className="inline-flex items-center gap-2 whitespace-nowrap aria-[current=step]:font-medium aria-[current=step]:text-foreground"
        >
          {index > 0 && <span aria-hidden="true" className="h-px w-6 bg-border" />}
          <span
            aria-hidden="true"
            className={`h-2 w-2 rounded-full border-[1.5px] ${index === current ? 'border-accent bg-accent' : index < current ? 'border-status-success bg-status-success' : 'border-border-strong'}`}
          />
          {step}
        </li>
      ))}
    </ol>
  );
}
export function AccountNotice({ error, children }: { error?: boolean; children: ReactNode }) {
  return (
    <p
      role={error ? 'alert' : 'status'}
      className={`rounded-lg border p-3 text-sm leading-6 ${error ? 'border-status-error/30 bg-status-error-tint text-status-error' : 'border-border bg-surface-muted text-secondary'}`}
    >
      {error ? <ErrorIcon className="mr-1.5 align-[-0.15em]" /> : null}
      {children}
    </p>
  );
}
export function BackToLogin() {
  const t = useT();
  return (
    <Link className="ui-focus-ring text-sm ui-link" href="/login">
      {t('account.backLogin')}
    </Link>
  );
}
