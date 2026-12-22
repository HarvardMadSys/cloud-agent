'use client';

// How a common tool call reads, from `readToolCall`: a command as `$ command`
// under its description, with its exit code and the end of what it printed; a
// read as its file and lines; a write or an edit as its file, the lines it
// adds and removes, and those lines. A trajectory row draws the one-line
// form; the inspector and Detailed chat draw the whole call.

import { CHANGE_INK } from '@/components/features/agents/changeInks';
import { useT } from '@/components/providers';
import { changeDiff, lastLines, lineRangeText, type ToolCallReading } from './toolCallReading';

type ChangeReading = Extract<ToolCallReading, { kind: 'change' }>;

/** The lines of a change drawn before the rest is left to the Payload tab or the record. */
export const DIFF_LINE_LIMIT = 200;
/** The lines at the end of a command's output its summary shows. */
export const OUTPUT_TAIL_LINES = 12;

/** The lines a change adds and, for an edit, removes. A write's earlier file is not recorded. */
export function DiffCounts({ reading }: { reading: ChangeReading }) {
  const t = useT();
  const { added, removed } = changeDiff(reading);
  // An edit whose old and new text match changes nothing; `+0 −0` reads as a glitch.
  // The line counts cannot tell: an edit of only a final line break counts 0 and 0.
  if (!reading.write && reading.edits.every((edit) => edit.before === edit.after)) {
    return (
      <span className="shrink-0 whitespace-nowrap font-sans text-muted">
        {t('toolCall.noChange')}
      </span>
    );
  }
  return (
    <span
      className="shrink-0 whitespace-nowrap font-mono tabular-nums"
      title={
        reading.write
          ? t('toolCall.addedLines', { count: added })
          : t('toolCall.changedLines', { added, removed })
      }
    >
      <span className={CHANGE_INK.added}>+{added}</span>
      {reading.write ? null : (
        <>
          {' '}
          <span className="text-rose-700 dark:text-rose-400">−{removed}</span>
        </>
      )}
    </span>
  );
}

/**
 * A call's reading on one line: a command's description then `$ command`, a
 * read's file and lines, a change's file and counts. The line is cut by the
 * row that holds it.
 */
export function ToolCallRowText({ reading }: { reading: ToolCallReading }) {
  const t = useT();
  if (reading.kind === 'command') {
    return (
      <>
        {reading.description ? (
          <span className="mr-2 font-sans text-gray-700 dark:text-gray-300">
            {reading.description}
          </span>
        ) : null}
        <span aria-hidden="true" className="select-none text-muted">
          ${' '}
        </span>
        <span>{reading.command}</span>
      </>
    );
  }
  return (
    <>
      <span className="mr-2">{reading.path}</span>
      {reading.kind === 'read' ? (
        reading.lines ? (
          <span className="font-sans text-muted">{lineRangeText(t, reading.lines)}</span>
        ) : null
      ) : (
        <DiffCounts reading={reading} />
      )}
    </>
  );
}

const DIFF_LINE = {
  hunk: 'text-muted',
  ctx: 'text-gray-700 dark:text-gray-300',
  add: 'bg-emerald-50 text-emerald-900 dark:bg-emerald-500/10 dark:text-emerald-200',
  del: 'bg-rose-50 text-rose-900 dark:bg-rose-500/10 dark:text-rose-200',
} as const;
const DIFF_SIGN = { hunk: '', ctx: ' ', add: '+', del: '-' } as const;
/** What a screen reader hears before a line the drawn sign marks as added or removed. */
const DIFF_SPOKEN = { add: 'toolCall.addedLine', del: 'toolCall.removedLine' } as const;

/** A change's lines as a diff, its first `DIFF_LINE_LIMIT` drawn. */
export function InlineDiff({ reading }: { reading: ChangeReading }) {
  const t = useT();
  const { lines } = changeDiff(reading);
  // Cutting a single line would hide no more than the note costs.
  const shown = lines.length > DIFF_LINE_LIMIT + 1 ? lines.slice(0, DIFF_LINE_LIMIT) : lines;
  if (lines.length === 0) return <p className="text-[12px] text-muted">{t('toolCall.noLines')}</p>;
  return (
    <div className="min-w-0 space-y-1">
      <pre
        role="group"
        aria-label={t('toolCall.diff', { path: reading.path })}
        tabIndex={0}
        className="ui-focus-ring max-h-72 overflow-auto rounded-md border border-gray-200 py-1 font-mono text-[12px] leading-relaxed dark:border-white/10"
      >
        <code>
          {shown.map((line, index) => (
            <span key={index} className={`block min-w-max px-2 ${DIFF_LINE[line.marker]}`}>
              {line.marker === 'hunk' ? (
                '⋯'
              ) : (
                <>
                  {line.marker === 'ctx' ? null : (
                    <span className="sr-only select-none">{t(DIFF_SPOKEN[line.marker])} </span>
                  )}
                  <span aria-hidden="true" className="select-none pr-2 opacity-60">
                    {DIFF_SIGN[line.marker]}
                  </span>
                  {line.text || ' '}
                </>
              )}
            </span>
          ))}
        </code>
      </pre>
      {lines.length > shown.length ? (
        <p className="text-[12px] text-muted">
          {t('toolCall.moreLines', { count: lines.length - shown.length })}
        </p>
      ) : null}
    </div>
  );
}

/** The exit code a command's records state; only a non-zero one is red. */
export function ExitCodeBadge({ code }: { code: number }) {
  const t = useT();
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded px-1.5 py-0.5 font-mono text-[12px] ${
        code === 0
          ? 'bg-gray-100 text-gray-600 dark:bg-white/5 dark:text-gray-400'
          : 'bg-rose-50 text-rose-700 dark:bg-rose-500/10 dark:text-rose-300'
      }`}
    >
      {t('toolCall.exitCode', { code })}
    </span>
  );
}

const BLOCK =
  'max-h-60 overflow-auto whitespace-pre-wrap break-words rounded-md border border-gray-200 bg-gray-50 px-2.5 py-2 font-mono text-[12px] leading-relaxed text-gray-800 dark:border-white/10 dark:bg-gray-950 dark:text-gray-200';

/**
 * The end of what a command printed: `stderr` when its caller has it apart,
 * as for a failed command whose runtime recorded the stream, its output otherwise.
 */
export function OutputTail({ output, stderr }: { output?: string; stderr?: string }) {
  const t = useT();
  const source = stderr ?? output;
  if (!source?.trim()) return null;
  const { lines, total } = lastLines(source, OUTPUT_TAIL_LINES);
  return (
    <div className="min-w-0 space-y-1">
      <p className="flex flex-wrap items-baseline gap-x-2 text-[12px] text-gray-500 dark:text-gray-400">
        <span>{t(stderr ? 'toolCall.stderrEnd' : 'toolCall.outputEnd')}</span>
        {total > lines.length ? (
          <span className="text-muted">
            {t('toolCall.lastLines', { shown: lines.length, total })}
          </span>
        ) : null}
      </p>
      <pre className={BLOCK}>{lines.join('\n')}</pre>
    </div>
  );
}

/**
 * A call's whole reading, for the inspector: what it asked for, and for a
 * command the exit code its result states. The end of what a command printed
 * is the inspector's result preview (`OutputTail`); the Result tab has all of it.
 */
export function ToolCallReadingDetails({
  reading,
  exitCode,
}: {
  reading: ToolCallReading;
  exitCode: number | null;
}) {
  const t = useT();
  if (reading.kind === 'command') {
    return (
      <section aria-label={t('toolCall.command')} className="min-w-0 space-y-2">
        {reading.description ? (
          <h3 className="text-xs font-medium text-gray-800 dark:text-gray-100">
            {reading.description}
          </h3>
        ) : null}
        <pre className={BLOCK}>
          <span aria-hidden="true" className="select-none text-muted">
            ${' '}
          </span>
          {reading.command}
        </pre>
        {exitCode !== null ? <ExitCodeBadge code={exitCode} /> : null}
      </section>
    );
  }
  return (
    <section
      aria-label={t(reading.kind === 'read' ? 'toolCall.read' : 'toolCall.change')}
      className="min-w-0 space-y-2"
    >
      <p className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[12px]">
        <span className="min-w-0 break-all font-mono text-gray-800 dark:text-gray-200">
          {reading.path}
        </span>
        {reading.kind === 'read' ? (
          reading.lines ? (
            <span className="text-muted">{lineRangeText(t, reading.lines)}</span>
          ) : null
        ) : (
          <DiffCounts reading={reading} />
        )}
      </p>
      {reading.kind === 'change' ? <InlineDiff reading={reading} /> : null}
    </section>
  );
}
