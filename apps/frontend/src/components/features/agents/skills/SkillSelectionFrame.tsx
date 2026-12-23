'use client';

import Link from 'next/link';
import { useRef, type ReactNode, type RefObject } from 'react';
import { useLocale } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { SwapFade } from '@/components/ui/SwapFade';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SKILL_BUTTON, SKILL_PRIMARY } from './SkillDialog';

/**
 * The conversation's Skills dialog around its list. The list has one height
 * whether it is loading, empty or long, and scrolls inside it, so the dialog
 * keeps its size and its buttons their place while its content fades in.
 */
export function SkillSelectionFrame({
  phase,
  onClose,
  onApply,
  returnFocus,
  standIn,
  notes,
  children,
}: {
  /** What the list shows; it fades into the next one. */
  phase: 'loading' | 'error' | 'ready';
  onClose: () => void;
  /** Absent while the selection cannot be applied. */
  onApply?: () => void;
  returnFocus?: RefObject<HTMLElement>;
  standIn?: boolean;
  /** Under the list, such as why the selection cannot be applied. */
  notes?: ReactNode;
  children?: ReactNode;
}) {
  const { t, locale } = useLocale();
  const list = useRef<HTMLDivElement>(null);
  return (
    <DialogFrame
      title={t('skills.title')}
      description={t('skills.forThisConversation')}
      onClose={onClose}
      closeLabel={t('skills.dismiss')}
      initialFocus="input, textarea"
      lang={locale}
      returnFocus={returnFocus}
      standIn={standIn}
      footer={
        <>
          <Link href="/settings/plugins" className="mr-auto text-sm text-secondary underline">
            {t('skills.manage')}
          </Link>
          <button type="button" onClick={onClose} className={SKILL_BUTTON}>
            {t('skills.cancel')}
          </button>
          <button type="button" disabled={!onApply} onClick={onApply} className={SKILL_PRIMARY}>
            {t('skills.apply')}
          </button>
        </>
      }
    >
      <div className="relative">
        {/* Wider than its text by the room a switch's focus outline takes. */}
        <div ref={list} className="-mx-2 h-[min(15rem,40dvh)] overflow-y-auto px-2">
          {phase === 'loading' ? (
            <LoadingLine className="py-5 text-sm">{t('skills.loading')}</LoadingLine>
          ) : (
            children
          )}
        </div>
        <SwapFade on={phase} target={list} />
      </div>
      {notes}
      <p className="mt-3 text-xs text-secondary">{t('skills.appliesNext')}</p>
    </DialogFrame>
  );
}

/** The dialog while its own code is downloading: the same one, still loading. */
export function SkillSelectionLoading({
  onClose,
  returnFocus,
}: {
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement>;
}) {
  return (
    <SkillSelectionFrame standIn phase="loading" onClose={onClose} returnFocus={returnFocus} />
  );
}
