'use client';

import { useT } from '@/components/providers';

/** The Files pane header's button that shows or hides the file tree beside the preview. */
export function FileTreeToggle({ shown, onToggle }: { shown: boolean; onToggle: () => void }) {
  const t = useT();
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label={t(shown ? 'workspaceFiles.hideTree' : 'workspaceFiles.showTree')}
      aria-pressed={shown}
      className={`ui-icon-button ui-button-ghost shrink-0 ${shown ? 'bg-surface-hover text-foreground' : ''}`}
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
    </button>
  );
}
