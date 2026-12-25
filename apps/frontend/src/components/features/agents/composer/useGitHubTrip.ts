'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { failure, say, type Translator } from '@/lib/i18n/translate';
import { leaving as gone } from '@/lib/useAction';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { githubAccessUrl, leaveFor } from '../githubAccess';
import { onGitHubAccessRequest, rememberReturn } from '../githubReturn';
import { forgetComposerConfig } from './keptComposerConfig';

type ReturnDraft = NonNullable<Parameters<typeof rememberReturn>[1]>;

/**
 * New task's trips to GitHub, to connect the App or give it a repository, which come back here
 * with the draft intact. The sidebar's getting-started step asks for one through
 * `onGitHubAccessRequest`. `leaving` names the trip on its way.
 */
export function useGitHubTrip({
  initialRepo,
  userId,
  temporary,
  returnDraft,
  saveDraft,
  repositoryDraft,
  setError,
  t,
}: {
  initialRepo?: string;
  userId?: string;
  temporary: boolean;
  /** What the composer holds, to fill it in again on the way back. */
  returnDraft: ReturnDraft;
  saveDraft: (value: string) => void;
  /** The saved draft with no repository chosen. */
  repositoryDraft: () => string;
  setError: (error: string | null) => void;
  t: Translator;
}) {
  const router = useRouter();
  const [leaving, setLeaving] = useState<'connect' | 'manage' | null>(null);

  /** Go to GitHub for one step and come back here with the draft intact. */
  async function goToGitHub(kind: 'connect' | 'manage') {
    setLeaving(kind);
    setError(null);
    // Either trip is for a repository: come back to the picker, not to the temporary workspace.
    if (temporary) saveDraft(repositoryDraft());
    rememberReturn(
      // A temporary workspace's link would ask for one again, ahead of the draft.
      initialRepo && initialRepo !== TEMPORARY_WORKSPACE
        ? `/?repo=${encodeURIComponent(initialRepo)}`
        : '/',
      returnDraft,
      userId,
    );
    try {
      const url = await githubAccessUrl(kind);
      if (url) {
        // The trip changes what the account's last answer says.
        forgetComposerConfig();
        leaveFor(url);
        await gone();
      } else router.push('/settings/integrations');
    } catch (cause: unknown) {
      setError(say(t, failure(cause, 'composer.loadConfigFailed')));
    }
    setLeaving(null);
  }

  // The sidebar's getting-started step leaves from here, so the draft goes with it.
  const goToGitHubRef = useRef(goToGitHub);
  goToGitHubRef.current = goToGitHub;
  useEffect(() => onGitHubAccessRequest((kind) => void goToGitHubRef.current(kind)), []);

  return { leaving, goToGitHub };
}
