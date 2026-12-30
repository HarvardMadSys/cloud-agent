'use client';

import { useId, type ComponentProps, type ReactNode } from 'react';
import { DialogCloseButton } from './DialogCloseButton';
import { ModalLayer } from './DialogFrame';
import { SCROLL_AREA } from './ScrollArea';

/**
 * A dialog at the window's right edge, as tall as it: one entry of a list, or the history of one
 * value, over the page it belongs to. On a phone it covers the page.
 */
export function Drawer({
  title,
  description,
  closeLabel = 'Close',
  children,
  footer,
  ...modal
}: Omit<
  ComponentProps<typeof ModalLayer>,
  'className' | 'layerClassName' | 'scrimClassName' | 'labelledBy' | 'describedBy'
> & {
  title: ReactNode;
  /** Under the title: where it belongs, or when it was. */
  description?: ReactNode;
  closeLabel?: string;
  /** Under what scrolls, and always in view. */
  footer?: ReactNode;
}) {
  const id = useId();
  return (
    <ModalLayer
      initialFocus="button[data-close]"
      {...modal}
      labelledBy={`${id}-title`}
      describedBy={description ? `${id}-description` : undefined}
      layerClassName="!items-stretch !justify-end"
      className="ui-drawer-panel -mb-safe-b -mr-safe-r -mt-safe-t !max-h-none border-border bg-surface-raised pb-safe-b pr-safe-r pt-safe-t text-foreground shadow-card sm:max-w-[27.5rem] sm:border-l"
    >
      <div className="flex shrink-0 items-start justify-between gap-3 pb-3 pl-6 pr-3 pt-[1.125rem]">
        <div className="min-w-0">
          <h2
            id={`${id}-title`}
            className="text-lg font-semibold leading-6 tracking-[-0.012em] [overflow-wrap:anywhere]"
          >
            {title}
          </h2>
          {description ? (
            <div id={`${id}-description`} className="mt-0.5 text-[13px] leading-5 text-muted">
              {description}
            </div>
          ) : null}
        </div>
        <DialogCloseButton label={closeLabel} data-close="" onClick={modal.onClose} />
      </div>
      {/* From a little higher, so that it does not cut the focus ring of what is first in it. */}
      <div className={`-mt-1 min-h-0 flex-auto px-6 pb-6 pt-1 ${SCROLL_AREA}`}>{children}</div>
      {footer ? (
        <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-border px-6 py-4">
          {footer}
        </div>
      ) : null}
    </ModalLayer>
  );
}
