'use client';

import Link from 'next/link';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { useT } from '@/components/providers/LocaleProvider';
import { ScreenMessage } from '@/components/ui/ScreenMessage';

/** What an address with no page behind it shows. Outside the app shell it is the page's `main`. */
export function PageNotFound({ as }: { as?: 'main' }) {
  const t = useT();
  useDocumentTitle({ key: 'notFound.title' });
  return (
    <ScreenMessage
      as={as}
      title={t('notFound.title')}
      actions={
        <Link href="/" className="ui-button ui-button-secondary">
          {t('notFound.home')}
        </Link>
      }
    >
      {t('notFound.body')}
    </ScreenMessage>
  );
}
