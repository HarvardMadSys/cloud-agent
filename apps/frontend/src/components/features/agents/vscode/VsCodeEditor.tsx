'use client';

import { useEffect, useRef, useState } from 'react';

import { useT, useTheme } from '@/components/providers';
import { ScreenMessage } from '@/components/ui/ScreenMessage';

import { followAgent } from './followAgent';
import { startEditor, type WorkspaceEditor } from './startEditor';
import { StartingVsCode } from './StartingVsCode';

export function VsCodeEditor({ jobId, extensions }: { jobId: string; extensions: string[] }) {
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
      extensions,
      unsupported: t('vscode.unsupported'),
      textOnly: t('vscode.textOnly'),
      notAllowed: t('vscode.notAllowed'),
    });
    started.current.then(setEditor, (cause: unknown) => {
      console.error(cause);
      setFailed(true);
    });
  }, [jobId, extensions, resolved, t]);

  const shownTheme = useRef(resolved);
  useEffect(() => {
    if (!editor || shownTheme.current === resolved) return;
    shownTheme.current = resolved;
    void editor.setTheme(resolved);
  }, [editor, resolved]);

  useEffect(() => {
    if (!editor) return undefined;
    const stop = followAgent(jobId, () => editor.refresh());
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
      <div ref={container} className="fixed bottom-clear-b left-safe-l right-safe-r top-clear-t" />
      {editor ? null : <StartingVsCode />}
    </>
  );
}
