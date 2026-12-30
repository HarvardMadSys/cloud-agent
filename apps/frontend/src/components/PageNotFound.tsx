'use client';

import Link from 'next/link';
import { useDocumentTitle } from '@/components/ui/DocumentTitle';
import { Nimbo } from '@/components/features/agents/composer/nimbo/Nimbo';
import { useT } from '@/components/providers/LocaleProvider';
import { buttonClass } from '@/components/ui/Button';
import { ScreenMessage } from '@/components/ui/ScreenMessage';

/** What an address with no page behind it shows. Outside the app shell it is the page's `main`. */
export function PageNotFound({ as }: { as?: 'main' }) {
  const t = useT();
  useDocumentTitle({ key: 'notFound.title' });
  return (
    <ScreenMessage
      as={as}
      figure={<Nimbo standing rest="stormy" />}
      title={t('notFound.title')}
      actions={
        <Link href="/" className={buttonClass('secondary')}>
          {t('notFound.home')}
        </Link>
      }
    >
      {t('notFound.body')}
    </ScreenMessage>
  );
}
