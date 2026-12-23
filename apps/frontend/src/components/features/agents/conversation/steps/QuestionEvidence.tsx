'use client';

import { useT } from '@/components/providers';
import type { AskedQuestion } from './questionReading';

function Choice({
  label,
  description,
  chosen,
}: {
  label: string;
  description?: string;
  chosen: boolean;
}) {
  const t = useT();
  return (
    <li className={`flex gap-2 ${chosen ? 'text-foreground' : 'text-muted'}`}>
      <span aria-hidden="true" className="w-3 shrink-0 text-center">
        {chosen ? '✓' : '·'}
      </span>
      <span className="min-w-0 [overflow-wrap:anywhere]">
        <span className={chosen ? 'font-medium' : undefined}>{label}</span>
        {chosen ? <span className="sr-only"> ({t('step.chosen')})</span> : null}
        {description ? <span className="text-muted">{` ${description}`}</span> : null}
      </span>
    </li>
  );
}

/** Whether an answer names `label`: alone, or as one of several joined by commas. */
function names(answer: string | undefined, label: string): boolean {
  return answer === label || (answer?.split(', ').includes(label) ?? false);
}

/** The agent's questions as the owner saw them, with what they chose or wrote. */
export function QuestionEvidence({ questions }: { questions: readonly AskedQuestion[] }) {
  return (
    <div className="space-y-3 px-3.5 py-2.5 text-[13px] leading-5">
      {questions.map(({ question, options, answer }, index) => {
        const offered = options.some(({ label }) => names(answer, label));
        return (
          <div key={index} className="space-y-1">
            <p className="text-foreground [overflow-wrap:anywhere]">{question}</p>
            <ul className="space-y-0.5">
              {options.map((option) => (
                <Choice key={option.label} {...option} chosen={names(answer, option.label)} />
              ))}
              {answer && !offered ? <Choice label={answer} chosen /> : null}
            </ul>
          </div>
        );
      })}
    </div>
  );
}
