'use client';
// What was entered on the page of one user and not saved: a decision then stays on the page, and
// whoever leaves it is asked first.
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import { useLeaveGuard } from '@/components/features/admin/values/useLeaveGuard';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { cachedListFormat } from '@/lib/intlCache';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import type { TranslationKey } from '@/lib/i18n/translate';

/** Says whether the part of the page with this heading holds something that is not saved. */
export type TellUnsaved = (part: TranslationKey, unsaved: boolean) => void;

/** The parts that hold something, in the order they were changed. */
export function useUnsaved() {
  const [parts, setParts] = useState<readonly TranslationKey[]>([]);
  const tell = useCallback<TellUnsaved>(
    (part, unsaved) =>
      setParts((all) => {
        if (all.includes(part) === unsaved) return all;
        return unsaved ? [...all, part] : all.filter((other) => other !== part);
      }),
    [],
  );
  return { parts, tell };
}

/** For a part of the page: tells of its own state, and that nothing is left once it has gone. */
export function useTellUnsaved(tell: TellUnsaved, part: TranslationKey, unsaved: boolean) {
  useEffect(() => {
    if (!unsaved) return undefined;
    tell(part, true);
    return () => tell(part, false);
  }, [tell, part, unsaved]);
}

/** Asks before `parts` are left behind, by a link, Back or closing the tab. */
export function LeaveQuestion({ parts }: { parts: readonly TranslationKey[] }) {
  const { locale, t } = useLocale();
  const { leave, stay } = useLeaveGuard(parts.length > 0);
  // While the question goes, what was left may be gone already.
  const asked = useRef(parts);
  if (parts.length) asked.current = parts;
  if (!leave) return null;
  const list = cachedListFormat(LOCALE_HTML_LANG[locale], 'and', { type: 'conjunction' });
  return (
    <DialogFrame
      title={t('adminAccounts.leave.title')}
      closeLabel={t('adminAccounts.leave.stay')}
      closeButton={false}
      onClose={stay}
      initialFocus="button[data-stay]"
      size="md"
      bodyDescribes
      footer={
        <>
          <Button onClick={leave}>{t('adminAccounts.leave.leave')}</Button>
          <Button look="primary" data-stay="" onClick={stay}>
            {t('adminAccounts.leave.stay')}
          </Button>
        </>
      }
    >
      <p className="text-sm leading-6 text-secondary">
        {t('adminAccounts.leave.unsaved', {
          parts: list.format(asked.current.map((part) => t(part))),
        })}
      </p>
    </DialogFrame>
  );
}
