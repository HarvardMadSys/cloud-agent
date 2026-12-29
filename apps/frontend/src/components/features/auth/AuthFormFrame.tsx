'use client';

import type { ReactNode } from 'react';
import { useDocumentTitle } from '@/components/ui/DocumentTitle';
import { PublicPageFrame } from '@/components/PublicPageFrame';
import '@/lib/i18n/dictionaries/accountParity';

/**
 * The frame of the signed-out account pages: the form alone in one centred
 * column on the page's own background, under a centred heading as the app's
 * new-task page sets its own.
 */
export function AuthFormFrame({
  title,
  steps,
  longForm = false,
  children,
}: {
  title: string;
  steps?: ReactNode;
  longForm?: boolean;
  children: ReactNode;
}) {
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
          <div className="text-center [&_ol]:justify-center">
            {steps}
            <h2
              id="auth-heading"
              className="text-balance text-[30px] font-semibold leading-9 tracking-[-0.026em] text-foreground"
            >
              {title}
            </h2>
          </div>
          <div className="mt-8 space-y-5">{children}</div>
        </section>
      </main>
    </PublicPageFrame>
  );
}
