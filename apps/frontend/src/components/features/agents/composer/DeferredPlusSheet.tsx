'use client';

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';
import { whenIdle } from '@/lib/whenIdle';
import { PlusButton, useFilePicker, type PlusMenuProps } from './ComposerPlusMenu';
import type { MessageOptions } from './PlusSheet';

type Props = ComponentProps<typeof import('./PlusSheet').PlusSheet>;

const Sheet = onDemand<Props>(
  async () => (await import('./PlusSheet')).PlusSheet,
  ({ onClose }, waiting) => (
    <WaitingSheet onClose={onClose}>
      <PartWaiting {...waiting} />
    </WaitingSheet>
  ),
);

function WaitingSheet({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  const t = useT();
  return (
    <DialogFrame
      sheet
      ground="cards"
      standIn
      title={t('attach.open')}
      closeLabel={t('attach.close')}
      onClose={onClose}
    >
      {children}
    </DialogFrame>
  );
}

/** The + button of a phone's message box, and its sheet, whose code comes once the page is idle. */
export function PlusSheetButton({
  onFiles,
  onOpen,
  disabled,
  modelRef,
  ...props
}: Omit<Props, 'first' | 'onClose' | 'leaveFor' | 'onPickFile'> &
  Pick<MessageOptions, 'modelRef'> &
  Pick<PlusMenuProps, 'onFiles'> & { onOpen: () => void; disabled: boolean }) {
  useEffect(() => whenIdle(() => void Sheet.load().catch(() => undefined)), []);
  const files = useFilePicker(onFiles);
  const [open, setOpen] = useState<{ at: 'model' | null } | null>(null);
  const next = useRef<(() => void) | null>(null);
  // Behind an open sheet nothing takes focus, so what needs it waits for the sheet to be gone.
  useEffect(() => {
    if (open) return;
    const act = next.current;
    next.current = null;
    act?.();
  }, [open]);
  const openAt = (at: 'model' | null) => {
    onOpen();
    setOpen({ at });
  };
  const close = useCallback(() => setOpen(null), []);
  return (
    <>
      <PlusButton
        open={open !== null}
        disabled={disabled}
        aria-haspopup="dialog"
        onClick={() => openAt(null)}
      />
      {files.input}
      <button ref={modelRef} type="button" hidden onClick={() => openAt('model')} />
      {open ? (
        <Sheet
          {...props}
          first={open.at}
          onPickFile={files.pick}
          onClose={close}
          leaveFor={(act) => {
            next.current = act;
            close();
          }}
        />
      ) : null}
    </>
  );
}
