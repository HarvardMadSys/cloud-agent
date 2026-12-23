'use client';

// From its own module, not the providers index: the task page's tests mock the
// index with only the session in it, and they render this button.
import { useT } from '@/components/providers/LocaleProvider';
import { say } from '@/lib/i18n/translate';
import { ErrorText } from '@/components/ui/ErrorText';
import type { ThreadHistoryControl } from './useThreadHistory';

export function ThreadHistoryButton({ history }: { history?: ThreadHistoryControl }) {
  const t = useT();
  if (!history?.hasOlder) return null;
  return (
    <div className="px-4 py-2 text-center text-xs text-secondary">
      <button
        type="button"
        className="ui-focus-ring rounded px-2 py-1 underline"
        disabled={history.loading}
        onClick={history.loadOlder}
      >
        {history.loading ? t('transcript.loadingOlder') : t('transcript.loadOlder')}
      </button>
      {history.error && <ErrorText role="alert">{say(t, history.error)}</ErrorText>}
    </div>
  );
}
