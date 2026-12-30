'use client';

import { useDocumentTitle } from '@/components/ui/DocumentTitle';
import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import { ScreenMessage } from '@/components/ui/ScreenMessage';
import { usePageIsEarlier } from '@/lib/earlierRelease';

/**
 * What an error boundary shows in place of the part of the app that threw while
 * rendering, with a Retry that renders that part again.
 *
 * The three boundaries differ only in how much they replace: `(agents)/error`
 * one page inside the agent shell, `error` a page outside it or the shell's own
 * layout, and `global-error` the root layout, document and all. The error's own
 * text is for the console, where React has already logged it.
 */
export function RenderErrorFallback({ reset }: { reset: () => void }) {
  const t = useT();
  const earlier = usePageIsEarlier();
  useDocumentTitle({ key: 'shell.renderError.title' });
  return (
    <ScreenMessage
      title={t('shell.renderError.title')}
      actions={
        <Button onClick={earlier ? () => window.location.reload() : reset}>
          {t(earlier ? 'deployment.reload' : 'common.retry')}
        </Button>
      }
    >
      {t(earlier ? 'deployment.earlier' : 'shell.renderError.body')}
    </ScreenMessage>
  );
}
