// Outside `(agents)`: VS Code takes the whole window, and brings a style sheet and shortcuts of its
// own that the shell must not share.
'use client';

import { useParams } from 'next/navigation';

import { VsCodeWorkspace } from '@/components/features/agents/vscode/VsCodeWorkspace';
import { ProtectedRoute } from '@/components/features/auth/ProtectedRoute';

export default function VsCodePage() {
  const { jobId } = useParams<{ jobId: string }>();
  return (
    <ProtectedRoute>
      <VsCodeWorkspace jobId={jobId} />
    </ProtectedRoute>
  );
}
