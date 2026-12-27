import { useEffect, useRef, useState, type ComponentProps } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers';
import { MENU_HEADING, MENU_POSITIONED, MENU_SURFACE } from '@/components/ui/menuStyles';
import { useAnchoredPopover, popoverContainer } from '@/components/ui/anchoredPopover';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { Tooltip } from '@/components/ui/Tooltip';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { CloseIcon } from '@/components/ui/icons';
import { moveFocusAmong } from '@/components/ui/listKeys';
import { onDemand, useLoadWhen } from '@/lib/onDemand';
import { DeferredCreateRepositoryDialog } from '../composer/DeferredCreateRepositoryDialog';
import { SIDEBAR_ICON_BUTTON } from './sidebarIconButton';
import { IconButton } from '@/components/ui/IconButton';

function tabStops(panel: HTMLElement): HTMLElement[] {
  return [...panel.querySelectorAll<HTMLElement>('button, input, a[href]')].filter(
    (element) => !element.matches(':disabled'),
  );
}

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

// Kept out of the app shell until the button is pointed at.
const Choices = onDemand<ChoicesProps>(
  () => import('./WorkspaceChoices').then((module) => module.WorkspaceChoices),
  (_, waiting) => (
    <div className="px-3 pb-3">
      <PartWaiting {...waiting} />
    </div>
  ),
);

/** Add an accessible repository to this account's sidebar without creating a task. */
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
  const panel = useRef<HTMLDivElement>(null);
  const [openFor, setOpenFor] = useState<string | null>(null);
  const [near, setNear] = useState(false);
  const [creatingFor, setCreatingFor] = useState<string | null>(null);
  const open = Boolean(openFor && openFor === userId);
  const style = useAnchoredPopover(open, trigger, panel, {
    gap: 6,
    width: 288,
    maxWidth: 320,
    preferredHeight: 300,
    maxHeight: 360,
  });
  const [container, setContainer] = useState<HTMLElement | null>(null);
  useDismissOutside(open, [panel, trigger], () => setOpenFor(null));
  useTopLayerEscape(open, () => close(), trigger);
  const close = () => {
    setOpenFor(null);
    trigger.current?.focus();
  };
  useLoadWhen(near, Choices);
  // The choices take the focus to their search. Until they are there, or where they could not be
  // downloaded, the panel has it, and Tab goes to its buttons.
  useEffect(() => {
    if (open && !panel.current!.contains(document.activeElement)) panel.current!.focus();
  }, [open]);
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
            setContainer(popoverContainer(trigger.current));
            setOpenFor(userId);
          }}
        >
          <AddWorkspaceIcon />
        </button>
      </Tooltip>
      {open &&
        createPortal(
          <div
            ref={panel}
            role="dialog"
            aria-label={t('sidebar.addWorkspace')}
            tabIndex={-1}
            style={style}
            className={`${MENU_SURFACE} ${MENU_POSITIONED} w-72 max-w-[calc(100vw-16px)] outline-none`}
            onKeyDown={(event) => {
              if (event.key === 'Tab') {
                // The panel is portalled, so tabbing out of it closes it and the tab order resumes
                // from its button.
                const stops = tabStops(panel.current!);
                const leaves = event.shiftKey ? [panel.current, stops[0]] : [stops.at(-1)];
                if (!leaves.includes(document.activeElement as HTMLElement)) return;
                if (event.shiftKey) event.preventDefault();
                close();
                return;
              }
              moveFocusAmong(
                event,
                panel.current!.querySelectorAll<HTMLElement>('[data-workspace-option]'),
                { field: panel.current!.querySelector('input') },
              );
            }}
          >
            <div className="flex items-center justify-between gap-2 px-1">
              <span className={MENU_HEADING}>{t('sidebar.addWorkspace')}</span>
              <IconButton onClick={close} label={t('sidebar.closeWorkspacePicker')} size="sm">
                <CloseIcon />
              </IconButton>
            </div>
            <Choices
              existing={existing}
              onSelect={onSelect}
              onCreate={() => {
                close();
                setCreatingFor(userId!);
              }}
              onClose={close}
            />
          </div>,
          container ?? document.body,
        )}
      <DeferredCreateRepositoryDialog
        key={userId}
        open={Boolean(userId && creatingFor === userId)}
        onClose={() => {
          setCreatingFor(null);
          trigger.current?.focus();
        }}
        onAvailable={(repo) => onSelect(repo)}
      />
    </>
  );
}
