'use client';

import dynamic from 'next/dynamic';

import '@/lib/i18n/dictionaries/workspacePanes';

import { DocumentTitle } from '@/components/ui/DocumentTitle';
import { useT } from '@/components/providers';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { ScreenMessage } from '@/components/ui/ScreenMessage';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAgentConfig } from '../useAgentConfig';
import { StartingVsCode } from './StartingVsCode';

// VS Code is several megabytes and runs in the browser alone.
const VsCodeEditor = dynamic(() => import('./VsCodeEditor').then((module) => module.VsCodeEditor), {
  ssr: false,
  loading: StartingVsCode,
});

/** A task's workspace in VS Code, where the deployment offers it. */
export function VsCodeWorkspace({ jobId }: { jobId: string }) {
  const t = useT();
  const { data: config, error, refetch } = useAgentConfig();
  return (
    <>
      <DocumentTitle title="VS Code" />
      {config?.vscode_enabled ? (
        <VsCodeEditor jobId={jobId} extensions={config.vscode_extensions} />
      ) : config ? (
        <ScreenMessage fill="window" title={t('vscode.offTitle')}>
          {t('vscode.off')}
        </ScreenMessage>
      ) : error ? (
        <RetryNotice
          layout="center"
          message={getErrorMessage(error)}
          onRetry={() => void refetch()}
        />
      ) : null}
    </>
  );
}
