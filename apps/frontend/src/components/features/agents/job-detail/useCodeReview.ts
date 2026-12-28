import { useEffect, useRef } from 'react';
import { useT } from '@/components/providers';
import type { AgentJobApi } from '@/lib/api/agents';
import { failure, say } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import type { AgentJob } from '../types';

/**
 * What Review does: it writes the prompt for the shown turn, and `open` starts its chat. Called
 * without a prompt, `open` shows the chat the turn already has, if any.
 */
export function useCodeReview({
  job,
  threadJobs,
  open,
  onError,
}: {
  job: AgentJob;
  threadJobs: AgentJobApi[];
  open: (prompt?: string) => boolean;
  onError: (error: string | null) => void;
}): () => void {
  const t = useT();
  const { run } = useAction();
  const mounted = useMountedRef();
  // The tabs can change while the prompt is downloaded.
  const latestOpen = useRef(open);
  useEffect(() => {
    latestOpen.current = open;
  });

  return () => {
    if (open()) return;
    void run(async () => {
      onError(null);
      try {
        const { codeReviewPrompt } = await import('../conversation/reviewPrompt');
        if (mounted.current) latestOpen.current(codeReviewPrompt(job, threadJobs));
      } catch (cause: unknown) {
        if (mounted.current) onError(say(t, failure(cause, 'review.startFailed')));
      }
    });
  };
}
