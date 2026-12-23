'use client';

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { ConfirmDialog, type ConfirmDialogProps } from './ConfirmDialog';

export type ConfirmQuestion = Pick<ConfirmDialogProps, 'title' | 'icon' | 'danger' | 'children'> & {
  confirmLabel: string;
};

interface Asked {
  question: ConfirmQuestion;
  answer: (yes: boolean) => void;
}

/**
 * Asks before an action, where the browser's own `confirm` would. `confirm` resolves true for a
 * yes, and false for a no, once the page is left, or while another question is open.
 * `confirmation` is the dialog: draw it wherever the component returns, since a question no longer
 * drawn is never answered.
 *
 * The page is not stopped while it asks, so what the caller checked before may have to be checked
 * again after.
 */
export function useConfirm({ cancelLabel, lang }: { cancelLabel: string; lang?: string }): {
  confirm: (question: ConfirmQuestion) => Promise<boolean>;
  confirmation: ReactNode;
} {
  const [asked, setAsked] = useState<Asked | null>(null);
  const open = useRef<Asked | null>(null);

  const answer = useCallback((yes: boolean) => {
    const current = open.current;
    open.current = null;
    setAsked(null);
    current?.answer(yes);
  }, []);
  useEffect(() => () => answer(false), [answer]);

  const confirm = useCallback((question: ConfirmQuestion) => {
    if (open.current) return Promise.resolve(false);
    return new Promise<boolean>((resolve) => {
      open.current = { question, answer: resolve };
      setAsked(open.current);
    });
  }, []);

  return {
    confirm,
    confirmation: asked && (
      <ConfirmDialog
        {...asked.question}
        cancelLabel={cancelLabel}
        lang={lang}
        onCancel={() => answer(false)}
        onConfirm={() => answer(true)}
      />
    ),
  };
}
