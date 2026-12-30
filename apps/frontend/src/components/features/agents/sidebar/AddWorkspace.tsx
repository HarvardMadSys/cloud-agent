import { useEffect, useRef, useState, type ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { Tooltip } from '@/components/ui/Tooltip';
import { onDemand, useLoadWhen, type Waiting } from '@/lib/onDemand';
import { SIDEBAR_ICON_BUTTON } from './sidebarIconButton';

export function AddWorkspaceIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      aria-hidden="true"
    >
      <path
        d="M14 6h-4L8 3H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7M19 2v8m-4-4h8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

type ChoicesProps = ComponentProps<typeof import('./WorkspaceChoices').WorkspaceChoices>;

function LoadingChoices({
  trigger,
  onClose,
  waiting,
}: Pick<ChoicesProps, 'trigger' | 'onClose'> & { waiting: Waiting }) {
  const t = useT();
  const panel = useRef<HTMLDivElement>(null);
  useDismissOutside(true, [panel, trigger], onClose);
  useTopLayerEscape(true, onClose, trigger);
  useEffect(() => panel.current?.focus(), []);
  return (
    <div
      ref={panel}
      role="dialog"
      aria-label={t('sidebar.addWorkspace')}
      tabIndex={-1}
      className="fixed left-1/2 top-1/2 z-50 w-72 max-w-full -translate-x-1/2 -translate-y-1/2 rounded-lg bg-surface p-3 shadow-lg"
      onKeyDown={(event) => {
        if (event.key !== 'Tab') return;
        if (
          event.shiftKey
            ? event.target !== panel.current
            : event.target === panel.current && waiting.retry
        )
          return;
        if (event.shiftKey) event.preventDefault();
        onClose();
      }}
    >
      <PartWaiting {...waiting} />
    </div>
  );
}

/** The projects to choose from, opened at `trigger`. */
export const WorkspacePicker = onDemand<ChoicesProps>(
  () => import('./WorkspaceChoices').then((module) => module.WorkspaceChoices),
  ({ trigger, onClose }, waiting) => (
    <LoadingChoices trigger={trigger} onClose={onClose} waiting={waiting} />
  ),
);

/** Add a single-repository or multi-repository project to this account's sidebar. */
export function AddWorkspace({
  userId,
  existing,
  onSelect,
}: {
  userId?: string;
  existing: string[];
  onSelect: (repo: string) => void;
}) {
  const t = useT();
  const trigger = useRef<HTMLButtonElement>(null);
  const [openFor, setOpenFor] = useState<string | null>(null);
  const [near, setNear] = useState(false);
  useLoadWhen(near, WorkspacePicker);
  const open = Boolean(openFor && openFor === userId);
  const close = () => {
    setOpenFor(null);
    trigger.current?.focus();
  };
  return (
    <>
      <Tooltip content={t('sidebar.addWorkspace')}>
        <button
          ref={trigger}
          type="button"
          aria-label={t('sidebar.addWorkspace')}
          aria-haspopup="dialog"
          aria-expanded={open}
          disabled={!userId}
          className={`${SIDEBAR_ICON_BUTTON} disabled:opacity-50`}
          onPointerEnter={() => setNear(true)}
          onFocus={() => setNear(true)}
          onClick={() => {
            if (open) return close();
            if (!userId) return;
            setOpenFor(userId);
          }}
        >
          <AddWorkspaceIcon />
        </button>
      </Tooltip>
      {open ? (
        <WorkspacePicker
          existing={existing}
          trigger={trigger}
          onSelect={onSelect}
          onClose={close}
        />
      ) : null}
    </>
  );
}
