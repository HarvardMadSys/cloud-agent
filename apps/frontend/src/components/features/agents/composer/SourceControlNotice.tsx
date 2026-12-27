'use client';

import { useLayoutEffect, useRef, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { ConnectSourceControl } from './ConnectSourceControl';

export function SourceControlNotice({
  locked,
  noRepositories,
  unreachable,
  leaving,
  submitting,
  goToGitHub,
  setCreateRepositoryOpen,
  taskBox,
  onRetry,
  retrying,
}: {
  locked: boolean;
  noRepositories: boolean;
  /** GitHub did not answer for all of the account's repositories. */
  unreachable: boolean;
  leaving: 'connect' | 'manage' | null;
  submitting: boolean;
  goToGitHub: (kind: 'connect' | 'manage') => Promise<void>;
  setCreateRepositoryOpen: (open: boolean) => void;
  /** Takes the focus from a button that goes with the notice. */
  taskBox: RefObject<HTMLTextAreaElement>;
  onRetry: () => void;
  retrying: boolean;
}) {
  const t = useT();
  const root = useRef<HTMLDivElement>(null);
  // Before the notice and its button leave the page, which would lose the focus.
  useLayoutEffect(() => {
    const notice = root.current;
    const backToTask = () => taskBox.current?.focus();
    return () => {
      if (notice?.contains(document.activeElement)) backToTask();
    };
  }, [taskBox]);
  return (
    <div ref={root} className="mt-5">
      {locked ? (
        <ConnectSourceControl needs="service" />
      ) : unreachable ? (
        <ConnectSourceControl needs="github" onAction={onRetry} pending={retrying} />
      ) : noRepositories ? (
        <>
          <ConnectSourceControl
            needs="repositories"
            onAction={() => void goToGitHub('manage')}
            pending={leaving === 'manage'}
          />
          <button
            type="button"
            disabled={submitting}
            onClick={() => {
              if (!submitting) setCreateRepositoryOpen(true);
            }}
            className="ui-press mt-3 rounded-lg px-3 py-2 text-sm font-medium text-foreground enabled:hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
          >
            {t('repositoryCreate.title')}
          </button>
        </>
      ) : null}
    </div>
  );
}
