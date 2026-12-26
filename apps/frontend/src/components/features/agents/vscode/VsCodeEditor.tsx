'use client';

import { useEffect, useRef, useState } from 'react';

import { useT, useTheme } from '@/components/providers';
import { ScreenMessage } from '@/components/ui/ScreenMessage';
import { getAgentJob } from '@/lib/api/agents';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { isBusyJob } from '../conversationJob';
import { startEditor, type WorkspaceEditor } from './startEditor';
import { StartingVsCode } from './StartingVsCode';

/** How often the page asks whether the agent is at work, and then reads its changes. */
const FOLLOW_MS = 5000;

/** Reads the workspace again while the agent works, and once more when it has finished. */
function followAgent(jobId: string, editor: WorkspaceEditor): () => void {
  let wasBusy = false;
  return pollWhileVisible(async () => {
    // Only the turn's row is read while nothing runs, so an open page does not keep an idle
    // sandbox up.
    const busy = isBusyJob(await getAgentJob(jobId));
    if (busy || wasBusy) await editor.refresh();
    wasBusy = busy;
    return FOLLOW_MS;
  }, FOLLOW_MS);
}

export function VsCodeEditor({ jobId }: { jobId: string }) {
  const t = useT();
  const { resolved } = useTheme();
  const container = useRef<HTMLDivElement>(null);
  const started = useRef<Promise<WorkspaceEditor> | null>(null);
  const [editor, setEditor] = useState<WorkspaceEditor | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!container.current) return;
    const { current: element } = container;
    // Once, whatever else changes: VS Code cannot be started again in the same page.
    started.current ??= startEditor(element, {
      jobId,
      theme: resolved,
      unsupported: t('vscode.unsupported'),
      textOnly: t('vscode.textOnly'),
    });
    started.current.then(setEditor, (cause: unknown) => {
      console.error(cause);
      setFailed(true);
    });
  }, [jobId, resolved, t]);

  const shownTheme = useRef(resolved);
  useEffect(() => {
    if (!editor || shownTheme.current === resolved) return;
    shownTheme.current = resolved;
    void editor.setTheme(resolved);
  }, [editor, resolved]);

  useEffect(() => {
    if (!editor) return undefined;
    const stop = followAgent(jobId, editor);
    const ask = (event: BeforeUnloadEvent) => {
      if (editor.hasUnsaved()) event.preventDefault();
    };
    const close = (event: PageTransitionEvent) => {
      if (!event.persisted) editor.closeTerminals();
    };
    window.addEventListener('beforeunload', ask);
    window.addEventListener('pagehide', close);
    return () => {
      stop();
      window.removeEventListener('beforeunload', ask);
      window.removeEventListener('pagehide', close);
    };
  }, [editor, jobId]);

  if (failed) {
    return (
      <ScreenMessage fill="window" title={t('vscode.failedTitle')} alert>
        {t('vscode.failed')}
      </ScreenMessage>
    );
  }
  return (
    <>
      <div ref={container} className="fixed inset-0" />
      {editor ? null : <StartingVsCode />}
    </>
  );
}
