'use client';

import { useId, useRef, type FormEventHandler, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { ExitGhost } from '@/lib/exitGhost';
import { menuOpenIn } from '@/lib/geometry';
import { SCROLL_AREA } from './ScrollArea';
import { DialogCloseButton } from './DialogCloseButton';
import { AfterLoadingDialog, LoadingDialogExit } from './dialogMotion';
import { MODAL_POPUP, useModalDialog } from './useModalDialog';

const SIZES = {
  sm: 'max-w-sm',
  md: 'max-w-md',
  lg: 'max-w-lg',
  xl: 'max-w-xl',
  '2xl': 'max-w-2xl',
  '3xl': 'max-w-3xl',
  '4xl': 'max-w-4xl',
};

/** Whether `target` is a text field of the dialog itself, not a menu's search box. */
function isTextField(target: EventTarget, panel: HTMLElement): boolean {
  if (!(target instanceof HTMLElement) || !panel.contains(target)) return false;
  if (target.closest(`[${MODAL_POPUP}]`)) return false;
  if (target instanceof HTMLTextAreaElement) return true;
  return target instanceof HTMLInputElement && !['checkbox', 'radio'].includes(target.type);
}

interface ModalProps {
  onClose: () => void;
  /** A request is running: nothing closes the dialog until it ends. */
  busy?: boolean;
  /** Selector of the control to focus first. */
  initialFocus?: string;
  /** Where focus goes on close, when the dialog's opener is gone by then. */
  returnFocus?: RefObject<HTMLElement>;
  /** Whether Back closes it on a wide screen too, as on a phone. */
  backCloses?: boolean;
  /**
   * Whether a press outside closes the dialog. Left out, it does until something is typed in one of
   * its text fields. `true` is for a dialog whose `onClose` asks before it drops anything.
   */
  closeOnScrim?: boolean;
  /** The language of the words in it, for a page that is not in the reader's. */
  lang?: string;
  /** Shown while the code of the dialog that takes its place is downloading. */
  standIn?: boolean;
  children: ReactNode;
}

/**
 * What every modal does, without a look: the scrim, focus, Escape, the entrance and the exit. Only
 * a dialog that has a look of its own uses it; the others are a `DialogFrame`.
 */
export function ModalLayer({
  onClose,
  busy = false,
  initialFocus,
  returnFocus,
  backCloses,
  closeOnScrim,
  lang,
  standIn = false,
  labelledBy,
  describedBy,
  layerClassName = 'p-4',
  scrimClassName = '',
  className,
  children,
}: ModalProps & {
  labelledBy: string;
  describedBy?: string;
  /** The room kept around the panel. */
  layerClassName?: string;
  scrimClassName?: string;
  className: string;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const typed = useRef(false);
  /** The press under way closes a menu of the dialog, and so not the dialog. */
  const closesMenu = useRef(false);
  useModalDialog(panel, { busy, onClose, initialFocus, returnFocus, backCloses });

  if (typeof document === 'undefined') return null;
  return createPortal(
    <div
      className={`fixed bottom-clear-b left-safe-l right-safe-r top-clear-t z-[60] flex items-center justify-center ${layerClassName}`}
    >
      {/* Escape and the dialog's own buttons are its keyboard and screen reader equivalents. */}
      <div
        aria-hidden="true"
        data-dialog-scrim=""
        onPointerDown={() => {
          closesMenu.current = panel.current !== null && menuOpenIn(panel.current);
        }}
        onClick={() => {
          if (closesMenu.current) closesMenu.current = false;
          else if (!busy && (closeOnScrim ?? !typed.current)) onClose();
        }}
        className={`ui-scrim fixed inset-0 cursor-default ${scrimClassName}`}
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
        aria-describedby={describedBy}
        aria-busy={busy || undefined}
        lang={lang}
        onChange={(event) => {
          if (isTextField(event.target, event.currentTarget)) typed.current = true;
        }}
        className={`ui-dialog-panel relative flex max-h-full w-full flex-col ${className}`}
      >
        {children}
      </div>
      {standIn ? (
        <LoadingDialogExit />
      ) : (
        <>
          <AfterLoadingDialog />
          <ExitGhost />
        </>
      )}
    </div>,
    document.body,
  );
}

export interface DialogFrameProps extends Omit<ModalProps, 'children'> {
  title: ReactNode;
  /** A mark beside the title, red for a dialog about to take something away. */
  icon?: ReactNode;
  iconTone?: 'neutral' | 'danger';
  /** Before the title: the way back to what the dialog showed first. */
  back?: ReactNode;
  description?: ReactNode;
  /** Beside the close button: a count, or a menu of further actions. */
  headerEnd?: ReactNode;
  /** Names the close button. */
  closeLabel: string;
  /** Off for a question, whose footer has every answer to it. */
  closeButton?: boolean;
  /** Between the header and what scrolls, and always in view: tabs, or the fields above them. */
  toolbar?: ReactNode;
  children?: ReactNode;
  /** The body is what the dialog says, so a screen reader reads it on opening. */
  bodyDescribes?: boolean;
  footer?: ReactNode;
  /** Makes the body and the footer one form. */
  onSubmit?: FormEventHandler<HTMLFormElement>;
  noValidate?: boolean;
  size?: keyof typeof SIZES;
  /** One height whatever it shows, so that changing tabs does not resize it. */
  tall?: boolean;
  /** On a narrow screen it comes up from the bottom edge, the width of the screen. */
  sheet?: boolean;
  /** `cards` is a shade off the cards its content stands on (`SheetList`). */
  ground?: keyof typeof GROUNDS;
}

const GROUNDS = {
  page: { panel: 'bg-surface', head: 'px-6 pb-4 pt-5', body: 'px-6 pb-5' },
  cards: {
    panel: 'bg-surface-hover dark:bg-surface',
    head: 'px-5 pb-1 pt-4 [&>:first-child]:items-center [&>:nth-child(2)]:-mt-1.5',
    body: 'px-4 pb-4',
  },
};

// Its ground reaches the screen's edge, under what covers it there.
const SHEET =
  'ui-sheet-panel max-[899px]:-mb-safe-b max-[899px]:max-h-[min(92dvh,100%)] max-[899px]:max-w-none max-[899px]:rounded-b-none max-[899px]:rounded-t-[20px] max-[899px]:border-x-0 max-[899px]:border-b-0 max-[899px]:pb-safe-b';

const shape = ({ size = 'xl', tall, sheet }: Pick<DialogFrameProps, 'size' | 'tall' | 'sheet'>) =>
  `${SIZES[size]} ${tall ? 'h-[min(46rem,100%)]' : ''} ${sheet ? SHEET : ''}`;

function DialogHead({
  id,
  title,
  icon,
  iconTone = 'neutral',
  back,
  description,
  headerEnd,
  closeLabel,
  closeButton = true,
  className,
  busy,
  onClose,
}: Pick<
  DialogFrameProps,
  | 'title'
  | 'icon'
  | 'iconTone'
  | 'back'
  | 'description'
  | 'headerEnd'
  | 'closeLabel'
  | 'closeButton'
  | 'busy'
  | 'onClose'
> & { id: string; className: string }) {
  return (
    <div className={`shrink-0 ${className}`}>
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 items-center gap-3">
          {back}
          {icon ? (
            <span
              className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${iconTone === 'danger' ? 'bg-status-error-tint text-status-error' : 'bg-surface-muted text-foreground'}`}
            >
              {icon}
            </span>
          ) : null}
          <div className="min-w-0">
            <h2 id={`${id}-title`} className="break-words text-lg font-semibold text-foreground">
              {title}
            </h2>
          </div>
        </div>
        {headerEnd || closeButton ? (
          <div className="flex shrink-0 items-center gap-1">
            {headerEnd}
            {closeButton ? (
              <DialogCloseButton
                label={closeLabel}
                data-close=""
                disabled={busy}
                onClick={onClose}
              />
            ) : null}
          </div>
        ) : null}
      </div>
      {description ? (
        <div
          id={`${id}-description`}
          className={`mt-1 text-sm text-secondary ${icon ? 'sm:pl-12' : ''}`}
        >
          {description}
        </div>
      ) : null}
    </div>
  );
}

/**
 * The app's one dialog: a title and its close button that stay in view, a body that scrolls, and a
 * footer with the answers.
 */
export function DialogFrame({
  title,
  icon,
  iconTone,
  back,
  description,
  headerEnd,
  closeLabel,
  closeButton,
  toolbar,
  children,
  bodyDescribes = false,
  footer,
  onSubmit,
  noValidate,
  size,
  tall,
  sheet,
  ground = 'page',
  initialFocus = 'button[data-close]',
  ...modal
}: DialogFrameProps) {
  const id = useId();
  const describedBy = description ? `${id}-description` : bodyDescribes ? `${id}-body` : undefined;
  const content = (
    <>
      {toolbar ? <div className="shrink-0">{toolbar}</div> : null}
      {children ? (
        <div
          id={`${id}-body`}
          className={`min-h-0 flex-auto ${GROUNDS[ground].body} ${SCROLL_AREA}`}
        >
          {children}
        </div>
      ) : null}
      {footer ? (
        <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-border px-6 py-4">
          {footer}
        </div>
      ) : null}
    </>
  );
  return (
    <ModalLayer
      {...modal}
      initialFocus={initialFocus}
      labelledBy={`${id}-title`}
      describedBy={describedBy}
      layerClassName={sheet ? 'p-4 max-[899px]:items-end max-[899px]:p-0' : undefined}
      className={`${shape({ size, tall, sheet })} overflow-hidden rounded-2xl border border-border text-foreground shadow-card ${GROUNDS[ground].panel}`}
    >
      <DialogHead
        {...{ id, title, icon, iconTone, back, description, headerEnd, closeLabel, closeButton }}
        className={GROUNDS[ground].head}
        busy={modal.busy}
        onClose={modal.onClose}
      />
      {onSubmit ? (
        <form
          onSubmit={onSubmit}
          noValidate={noValidate}
          className="flex min-h-0 flex-auto flex-col"
        >
          {content}
        </form>
      ) : (
        content
      )}
    </ModalLayer>
  );
}
