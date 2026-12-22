'use client';

import type { ReactNode } from 'react';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { PublicPageFrame } from '@/components/PublicPageFrame';
import { useT } from '@/components/providers/LocaleProvider';

/**
 * The frame of the signed-out account pages: the form alone in one centred
 * column on the page's own background, as the home page and the app's new-task
 * page set their content, with the product's line under it.
 */
export function AuthFormFrame({
  title,
  description,
  steps,
  longForm = false,
  children,
}: {
  title: string;
  description?: string;
  steps?: ReactNode;
  longForm?: boolean;
  children: ReactNode;
}) {
  const t = useT();
  useDocumentTitle(title);
  return (
    <PublicPageFrame>
      <main
        className={`mx-auto flex w-full flex-1 flex-col items-center px-5 py-10 sm:px-8 sm:py-16 ${longForm ? '' : 'justify-center'}`}
      >
        <section
          aria-labelledby="auth-heading"
          className={`account-form w-full min-w-0 ${longForm ? 'max-w-[480px]' : 'max-w-[400px]'}`}
        >
          {steps}
          <h2
            id="auth-heading"
            className="text-[28px] font-semibold leading-tight tracking-[-0.03em] text-foreground"
          >
            {title}
          </h2>
          {description && <p className="mt-2 text-sm leading-6 text-secondary">{description}</p>}
          <div className="mt-7 space-y-5">{children}</div>
        </section>
        <p className="mt-12 text-pretty text-center text-xs leading-5 text-muted">
          {t('auth.artworkTitle')} {t('auth.artworkDescription')}
        </p>
      </main>
    </PublicPageFrame>
  );
}
