'use client';

import type { ReactNode } from 'react';
import { Fact, Facts } from '@/components/ui/Facts';
import { useT } from '@/components/providers/LocaleProvider';

/** A mail as it arrives: sender and subject over its text, which runs no script on this page. */
export function MailFrame({
  sender,
  subject,
  html,
  children,
}: {
  /** Left out where the page does not say it, and empty while it is read. Null: none is set. */
  sender?: string | null;
  subject: string | null;
  html: string | null;
  /** What stands in the text's place while there is none. */
  children?: ReactNode;
}) {
  const t = useT();
  return (
    <div className="mt-2 overflow-hidden rounded-xl border border-border">
      <Facts
        look="plain"
        className="border-b border-border bg-surface-muted px-[18px] py-3.5 !grid-cols-[4rem_minmax(0,1fr)]"
      >
        {sender !== undefined && (
          <Fact label={t('adminAccounts.mail.from')} tone={sender === null ? 'muted' : undefined}>
            <span className="block min-h-5 [overflow-wrap:anywhere]">
              {sender ?? t('adminAccounts.mail.noSender')}
            </span>
          </Fact>
        )}
        <Fact label={t('adminAccounts.mail.subject')}>
          <span className="block min-h-5 font-medium">{subject}</span>
        </Fact>
      </Facts>
      {html === null ? (
        <div className="flex h-80 items-center justify-center px-[18px] text-center text-sm text-muted">
          {children}
        </div>
      ) : (
        // A mail brings its own ink and no ground, so it stands on white in both themes.
        <iframe
          title={t('adminAccounts.mail.previewFrame')}
          sandbox=""
          className="block h-80 w-full bg-white dark:bg-white"
          srcDoc={html}
        />
      )}
    </div>
  );
}
