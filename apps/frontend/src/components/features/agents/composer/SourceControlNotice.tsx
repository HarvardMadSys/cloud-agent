'use client';

import { useT } from '@/components/providers';
import { ConnectSourceControl } from './ConnectSourceControl';

/**
 * What New task says above the box about GitHub: that it is down, or that it
 * gives the App no repository yet, with the ways to add one. Nothing otherwise.
 */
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
        className="mt-3 rounded-lg px-3 py-2 text-sm font-medium text-crimson-dark hover:bg-crimson/5 disabled:cursor-not-allowed disabled:opacity-50 dark:text-rose-300 dark:hover:bg-white/5"
      >
        {t('repositoryCreate.title')}
      </button>
    </div>
  ) : null;
}
