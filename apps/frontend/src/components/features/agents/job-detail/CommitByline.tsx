'use client';

import { useLocale } from '@/components/providers';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { TEMPORARY_WORKSPACE_COMMIT } from '@/lib/temporaryWorkspace';

type Commit = AgentGitWorkspaceApi['commits'][number];

/** Null for the platform's own commit, whose date is made up, and for one that cannot be read. */
function authoredAt({ sha, authored_at }: Commit): Date | null {
  const at = new Date(authored_at);
  return sha === TEMPORARY_WORKSPACE_COMMIT || Number.isNaN(at.getTime()) ? null : at;
}

/** Who made a commit and when, in the reader's language and time zone; to the second on hover. */
export function CommitByline({ commit }: { commit: Commit }) {
  const { locale } = useLocale();
  const lang = LOCALE_HTML_LANG[locale];
  const at = authoredAt(commit);
  if (!at) return <>{commit.author}</>;
  return (
    <>
      {commit.author} ·{' '}
      <time
        dateTime={commit.authored_at}
        title={at.toLocaleString(lang, { dateStyle: 'full', timeStyle: 'long' })}
      >
        {at.toLocaleString(lang, { dateStyle: 'medium', timeStyle: 'short' })}
      </time>
    </>
  );
}
