'use client';

import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { useTouchScreen } from '@/lib/touchScreen';
import { SendMark } from './SendMark';

/**
 * The new task's Run control. Its title names the choice Run is still waiting for, or the key that
 * runs, which a touch screen has not.
 */
export function RunButton({
  disabled,
  starting,
  missing,
  onRun,
}: {
  disabled: boolean;
  starting: boolean;
  missing: 'repository' | 'model' | null;
  onRun: () => void;
}) {
  const t = useT();
  const touch = useTouchScreen();
  const title = {
    repository: t('composer.chooseRepository'),
    model: t('composer.chooseModel'),
    none: touch ? undefined : t('composer.runTitle'),
  }[missing ?? 'none'];
  return (
    <Button
      look="primary"
      disabled={disabled}
      onClick={onRun}
      title={title}
      className="ml-auto h-9 shrink-0 gap-2 py-0 pl-3.5 pr-2.5 text-[13.5px] [@media(pointer:coarse)]:pr-3.5 phone:!h-11 phone:!min-h-0 phone:w-11 phone:rounded-full phone:!p-0"
    >
      <span className="phone:sr-only">{t(starting ? 'composer.starting' : 'composer.run')}</span>
      <span className="hidden phone:contents">
        <SendMark busy={starting} />
      </span>
      <svg
        aria-hidden="true"
        className="h-3.5 w-3.5 [@media(pointer:coarse)]:hidden phone:hidden"
        fill="none"
        viewBox="0 0 14 14"
        stroke="currentColor"
        strokeWidth={1.4}
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M11 3v3.5a2 2 0 0 1-2 2H3.5M6 6 3.5 8.5 6 11" />
      </svg>
    </Button>
  );
}
