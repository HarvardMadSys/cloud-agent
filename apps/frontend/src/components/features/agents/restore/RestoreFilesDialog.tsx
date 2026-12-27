'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { useLocale } from '@/components/providers/LocaleProvider';
import { About } from '@/components/ui/About';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { RetryNotice } from '@/components/ui/RetryNotice';
import {
  previewFileRestore,
  restoreFiles,
  type FileChangesApi,
} from '@/lib/api/agents/fileRestores';
import '@/lib/i18n/dictionaries/restoreDialog';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { failure, say, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';
import type { RestoreRequest } from './restoredFiles';
import { RestoreIcon } from './RestoreIcon';

const WORDS = {
  restore: { title: 'restore.title', scope: 'restore.scope', yes: 'restore.confirm' },
  undo: { title: 'restore.undoTitle', scope: 'restore.undoScope', yes: 'restore.putBack' },
  again: { title: 'restore.againTitle', scope: 'restore.againScope', yes: 'restore.again' },
} as const;

/** What happens to the files, the most drastic first. */
const PARTS = [
  ['goes', 'restore.goes'],
  ['changes', 'restore.changes'],
  ['returns', 'restore.returns'],
  ['left_alone', 'restore.leftAlone'],
] as const;

/** Whether the restore would do anything to the files. */
function changesFiles(changes: FileChangesApi): boolean {
  return PARTS.some(([part]) => part !== 'left_alone' && changes[part].count > 0);
}

function Changes({ changes }: { changes: FileChangesApi }) {
  const { locale, t } = useLocale();
  const number = (count: number) => count.toLocaleString(LOCALE_HTML_LANG[locale]);
  return (
    <div className="space-y-3">
      {PARTS.map(([part, words]) => {
        const { count, paths } = changes[part];
        if (!count) return null;
        return (
          <section key={part}>
            <h3 className="font-medium text-foreground">
              {t(`${words}.${count === 1 ? 'one' : 'other'}`, { count: number(count) })}
            </h3>
            <ul className="mt-1 max-h-32 overflow-y-auto font-mono text-xs leading-5">
              {paths.map((path) => (
                <li key={path} className="break-all">
                  {path}
                </li>
              ))}
              {count > paths.length ? (
                <li className="font-sans">
                  {t('restore.more', { count: number(count - paths.length) })}
                </li>
              ) : null}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

/** Shows what a restore would do to the files, and does it on a yes. */
export function RestoreFilesDialog({
  request,
  blocked,
  onClose,
  onDone,
  onSettled,
}: {
  request: RestoreRequest;
  /** Why no files can be restored now. A run may start while the dialog is open. */
  blocked: TranslationKey | null;
  onClose: () => void;
  onDone: () => void;
  /** A restore ended, or its answer did not come. */
  onSettled: () => void;
}) {
  const { t } = useLocale();
  const { kind, jobId, turn, reverses } = request;
  const id = useRef(request.id);
  // Whether it may have been done already, although no answer said so.
  const unanswered = useRef(request.sent ?? false);
  const [changes, setChanges] = useState<FileChangesApi | null>(null);
  const [unread, setUnread] = useState<Message | null>(null);
  const [reads, setReads] = useState(0);
  const describe = useCallback((cause: unknown) => say(t, failure(cause, 'restore.failed')), [t]);
  const { busy, error, run } = useAction(describe);

  async function confirm() {
    const done = await run(async () => {
      try {
        await restoreFiles(jobId, id.current, reverses);
      } catch (cause) {
        const refused = cause instanceof APIError && (cause.statusCode ?? 500) < 500;
        if (!refused) unanswered.current = true;
        if (refused && cause.code === 'restore_outdated') {
          // It will never be done. The next yes is to what the files are now.
          id.current = crypto.randomUUID();
          unanswered.current = false;
        }
        // The files may have changed since they were compared.
        setChanges(null);
        setReads((count) => count + 1);
        throw cause;
      } finally {
        onSettled();
      }
    });
    if (done) onDone();
  }

  const compared = (found: FileChangesApi) => {
    setChanges(found);
    if (!unanswered.current || changesFiles(found)) return;
    // It was done, or there is nothing left to do. Sending it again only makes that known.
    unanswered.current = false;
    void confirm();
  };
  const latest = useRef(compared);
  useEffect(() => {
    latest.current = compared;
  });

  useEffect(() => {
    setChanges(null);
    setUnread(null);
    if (blocked) return undefined;
    let current = true;
    previewFileRestore(jobId, reverses).then(
      (found) => {
        if (current) latest.current(found);
      },
      (cause: unknown) => {
        if (current) setUnread(failure(cause, 'restore.compareFailed'));
      },
    );
    return () => {
      current = false;
    };
  }, [jobId, reverses, reads, blocked]);

  const nothing = changes !== null && !changesFiles(changes);
  const words = WORDS[kind];
  return (
    <ConfirmDialog
      title={t(words.title, { turn })}
      icon={<RestoreIcon />}
      cancelLabel={t(nothing ? 'restore.close' : 'restore.cancel')}
      confirmLabel={nothing ? undefined : t(busy ? 'restore.restoring' : words.yes)}
      waiting={changes === null}
      busy={Boolean(busy)}
      error={error}
      onCancel={onClose}
      onConfirm={() => void confirm()}
    >
      {nothing ? null : (
        <p>
          {t(words.scope)}{' '}
          <About name={t('restore.aboutName')}>
            <p>{t('restore.aboutPackages')}</p>
            <p>{t('restore.aboutOpen')}</p>
            <p>{t('restore.aboutAgents')}</p>
          </About>
        </p>
      )}
      {nothing ? <p>{t('restore.nothing')}</p> : null}
      {blocked ? (
        <p>{t(blocked)}</p>
      ) : changes ? (
        <Changes changes={changes} />
      ) : unread ? (
        <RetryNotice message={say(t, unread)} onRetry={() => setReads((count) => count + 1)} />
      ) : (
        <LoadingLine>{t('restore.comparing')}</LoadingLine>
      )}
    </ConfirmDialog>
  );
}
