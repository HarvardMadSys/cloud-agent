'use client';

// From its own module, not the providers index: the task page's tests mock the
// index with only the session in it, and they render this button.
import { useT } from '@/components/providers/LocaleProvider';
import { say } from '@/lib/i18n/translate';
import { ErrorText } from '@/components/ui/ErrorText';
import { ShowMore } from '@/components/ui/ShowMore';
import type { ThreadHistoryControl } from '@/components/features/agents/reading/useThreadHistory';

export function ThreadHistoryButton({ history }: { history?: ThreadHistoryControl }) {
  const t = useT();
  if (!history?.hasOlder) return null;
  return (
    <div className="px-4 py-2 text-center text-xs text-secondary">
      <ShowMore busy={history.loading} onClick={history.loadOlder}>
        {history.loading ? t('transcript.loadingOlder') : t('transcript.loadOlder')}
      </ShowMore>
      {history.error && <ErrorText role="alert">{say(t, history.error)}</ErrorText>}
    </div>
  );
}
