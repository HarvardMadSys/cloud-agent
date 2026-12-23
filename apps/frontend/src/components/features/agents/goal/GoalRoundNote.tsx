'use client';

import type { ReactNode } from 'react';

import { DISCLOSURE_SUMMARY, DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { Markdown } from '@/components/ui/Markdown';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/dictionaries/en';
import type { GoalReport, GoalTurn } from '../types';
import { GoalIcon } from './GoalIcon';
import { useLoadedReport } from './loadedReport';

/** A line that says what happened with the goal, and opens to the rest of it. */
function GoalNote({
  label,
  badge,
  detail,
  className,
  blockKey,
  children,
}: {
  label: string;
  badge?: TranslationKey;
  /** The agent's reason, whose beginning the closed line shows. */
  detail?: string;
  className: string;
  blockKey?: string;
  children: ReactNode;
}) {
  const t = useT();
  return (
    <div data-block-key={blockKey} className={className}>
      <details className="group rounded-lg border border-dashed border-gray-300 px-3 py-2 dark:border-white/15">
        <summary className={`${DISCLOSURE_SUMMARY} flex-wrap text-xs text-secondary`}>
          <DisclosureChevron />
          <GoalIcon className="h-3.5 w-3.5 shrink-0" />
          <span className="mr-auto shrink-0">{label}</span>
          {badge ? (
            <span className="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-[12px] dark:bg-white/10">
              {t(badge)}
            </span>
          ) : null}
          {detail ? (
            <span
              className="min-w-0 max-w-64 truncate text-[12px] text-secondary group-open:hidden"
              title={detail}
            >
              {detail}
            </span>
          ) : null}
        </summary>
        <div className="mt-2 space-y-3 text-xs text-secondary">{children}</div>
      </details>
    </div>
  );
}

function ReportText({ reason, evidence }: { reason?: string; evidence: string[] }) {
  return (
    <>
      {reason ? <p className="mt-1 whitespace-pre-wrap break-words text-sm">{reason}</p> : null}
      {evidence.length > 0 ? (
        <ul className="mt-1 list-disc space-y-1 pl-4 text-sm">
          {evidence.map((item, index) => (
            <li key={index} className="whitespace-pre-wrap break-words">
              {item}
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );
}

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
  const { report: loaded } = useLoadedReport();
  const reason = goalTurn.reportDetail ?? loaded?.reason;
  const evidence = goalTurn.evidence ?? loaded?.evidence ?? [];
  return (
    <GoalNote
      label={t('turnNavigation.goalRound', { round: goalTurn.round ?? 1 })}
      badge={reportKey(goalTurn)}
      detail={reason}
      className="my-4"
      blockKey={blockKey}
    >
      {reason || evidence.length > 0 ? (
        <section>
          <h4 className="font-medium text-foreground">{t('goal.roundReport')}</h4>
          <ReportText reason={reason} evidence={evidence} />
        </section>
      ) : null}
      <section>
        <h4 className="font-medium text-foreground">{t('goal.roundPrompt')}</h4>
        <Markdown text={prompt} />
      </section>
    </GoalNote>
  );
}

/**
 * The report that an owner's turn under a goal ended with, under the reply that is shown without
 * it. The platform does not act on this one, so the outcome is only what the agent said.
 */
export function GoalReportNote({ report }: { report: GoalReport }) {
  const t = useT();
  return (
    <GoalNote
      label={t('goal.roundReport')}
      badge={OUTCOMES[report.outcome]}
      detail={report.reason}
      className="mt-3"
    >
      <ReportText reason={report.reason} evidence={report.evidence} />
    </GoalNote>
  );
}

const OUTCOMES = {
  complete: 'goal.reportComplete',
  needs_input: 'goal.reportNeedsInput',
} as const satisfies Record<GoalReport['outcome'], TranslationKey>;

/**
 * The badge for what a round said about the goal, or nothing. Read from the platform's own parse:
 * an unreadable report is shown as that, never as a completion, and an `absent` one is a round
 * that keeps working.
 */
function reportKey(turn: GoalTurn): TranslationKey | undefined {
  if (turn.reportParse === 'invalid' || turn.reportParse === 'unavailable') {
    return 'goal.reportUnreadable';
  }
  return turn.reportParse === 'valid' && turn.reportOutcome
    ? OUTCOMES[turn.reportOutcome]
    : undefined;
}
