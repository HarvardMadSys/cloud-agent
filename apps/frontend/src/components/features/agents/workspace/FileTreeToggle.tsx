'use client';

import { useT } from '@/components/providers';
import { IconButton } from '@/components/ui/IconButton';

export function FileTreeToggle({ shown, onToggle }: { shown: boolean; onToggle: () => void }) {
  const t = useT();
  return (
    <IconButton
      onClick={onToggle}
      label={t(shown ? 'workspaceFiles.hideTree' : 'workspaceFiles.showTree')}
      aria-pressed={shown}
      className={shown ? 'bg-surface-hover text-foreground' : ''}
    >
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.8}
        className="h-4 w-4"
      >
        <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
      </svg>
    </IconButton>
  );
}
