'use client';

import { DISCLOSURE_SUMMARY, DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { Markdown } from '@/components/ui/Markdown';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/dictionaries/en';
import type { GoalTurn } from '../types';
import { GoalIcon } from './GoalIcon';

/**
 * What an automatic round opens with. Not a bubble, because nobody wrote it. It opens to what the
 * agent reported at the round's end, which its reply is shown without, and to the prompt, the
 * platform's standing instruction that repeats every round.
 */
export function GoalRoundNote({
  goalTurn,
  prompt,
  blockKey,
}: {
  goalTurn: GoalTurn;
  prompt: string;
  blockKey?: string;
}) {
  const t = useT();
  const { reportDetail, evidence = [] } = goalTurn;
  const report = reportKey(goalTurn);
  return (
    <div data-block-key={blockKey} className="my-4">
      <details className="group rounded-lg border border-dashed border-gray-300 px-3 py-2 dark:border-white/15">
        <summary className={`${DISCLOSURE_SUMMARY} flex-wrap text-xs text-secondary`}>
          <DisclosureChevron />
          <GoalIcon className="h-3.5 w-3.5 shrink-0" />
          <span className="mr-auto shrink-0">
            {t('goal.turnWork', { round: goalTurn.round ?? 1 })}
          </span>
          {report ? (
            <span className="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-[12px] dark:bg-white/10">
              {t(report)}
            </span>
          ) : null}
          {reportDetail ? (
            <span
              className="min-w-0 max-w-64 truncate text-[12px] text-secondary group-open:hidden"
              title={reportDetail}
            >
              {reportDetail}
            </span>
          ) : null}
        </summary>
        <div className="mt-2 space-y-3 text-xs text-secondary">
          {reportDetail || evidence.length > 0 ? (
            <section>
              <h4 className="font-medium text-foreground">{t('goal.roundReport')}</h4>
              {reportDetail ? (
                <p className="mt-1 whitespace-pre-wrap break-words text-sm">{reportDetail}</p>
              ) : null}
              {evidence.length > 0 ? (
                <ul className="mt-1 list-disc space-y-1 pl-4 text-sm">
                  {evidence.map((item, index) => (
                    <li key={index} className="whitespace-pre-wrap break-words">
                      {item}
                    </li>
                  ))}
                </ul>
              ) : null}
            </section>
          ) : null}
          <section>
            <h4 className="font-medium text-foreground">{t('goal.roundPrompt')}</h4>
            <Markdown text={prompt} />
          </section>
        </div>
      </details>
    </div>
  );
}

/**
 * The badge for what a round said about the goal, or nothing. Read from the platform's own parse:
 * an unreadable report is shown as that, never as a completion, and an `absent` one is a round
 * that keeps working.
 */
function reportKey(turn: GoalTurn): TranslationKey | undefined {
  if (turn.reportParse === 'invalid' || turn.reportParse === 'unavailable') {
    return 'goal.reportUnreadable';
  }
  if (turn.reportParse !== 'valid') return undefined;
  if (turn.reportOutcome === 'complete') return 'goal.reportComplete';
  if (turn.reportOutcome === 'needs_input') return 'goal.reportNeedsInput';
  return undefined;
}
