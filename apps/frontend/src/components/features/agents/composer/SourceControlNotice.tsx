'use client';

import { useT } from '@/components/providers';
import { ConnectSourceControl } from './ConnectSourceControl';

export function SourceControlNotice({
  locked,
  noRepositories,
  leaving,
  submitting,
  goToGitHub,
  setCreateRepositoryOpen,
}: {
  locked: boolean;
  noRepositories: boolean;
  leaving: 'connect' | 'manage' | null;
  submitting: boolean;
  goToGitHub: (kind: 'connect' | 'manage') => Promise<void>;
  setCreateRepositoryOpen: (open: boolean) => void;
}) {
  const t = useT();
  return locked ? (
    <div className="mt-5">
      <ConnectSourceControl unavailable />
    </div>
  ) : noRepositories ? (
    <div className="mt-5">
      <ConnectSourceControl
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
    </div>
  ) : null;
}
