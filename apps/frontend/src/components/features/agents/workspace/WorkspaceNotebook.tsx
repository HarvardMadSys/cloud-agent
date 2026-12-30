'use client';

import { memo, useMemo, useRef, useState } from 'react';

import { useLocale, useT } from '@/components/providers';
import { CodeBox } from '@/components/ui/CodeBox';
import { costsTooMuch } from '@/components/ui/markdownCost';
import { ShowMore } from '@/components/ui/ShowMore';
import { highlightFence } from '@/lib/codeHighlight';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

import { DrawingFrame, emptyDrawing } from './DrawingFrame';
import type { Notebook, NotebookCell, NotebookOutput } from './notebook';
import { MAX_PREVIEW_LINES, PreviewLimit, TokenLine } from './WorkspaceCode';
import { WorkspaceMarkdown } from './WorkspaceMarkdown';

/** Cells drawn at a time, and outputs of one cell. */
const DRAWN_CELLS = 200;
const DRAWN_OUTPUTS = 20;
/**
 * Markdown drawn in all, where 1 is what one text may hold. Of the kinds measured, a notebook as
 * large as a preview gets holds up to 2.5: formulas, tables of data or pasted pictures throughout.
 */
const DRAWN_MARKDOWN = 3;

/**
 * The cells as they are drawn. Where all their Markdown would take the page too long, each cell and
 * output may hold an equal part of what is drawn in all, and one that holds more is plain text.
 */
function drawable(cells: NotebookCell[]): NotebookCell[] {
  const all = cells.flatMap((cell) => {
    if (cell.kind === 'markdown') return cell.source;
    const outputs = cell.kind === 'code' ? cell.outputs : [];
    return outputs.flatMap((output) => (output.kind === 'markdown' ? output.text : []));
  });
  if (!costsTooMuch(all, DRAWN_MARKDOWN)) return cells;
  // One over the limit of a single text is plain text anyway, and takes nothing from the others.
  const texts = all.filter((text) => !costsTooMuch(text));
  if (!costsTooMuch(texts, DRAWN_MARKDOWN)) return cells;
  const tooMuch = (text: string) => costsTooMuch(text, DRAWN_MARKDOWN / texts.length);
  return cells.map((cell): NotebookCell => {
    if (cell.kind === 'markdown')
      return tooMuch(cell.source) ? { kind: 'raw', source: cell.source } : cell;
    if (cell.kind === 'raw') return cell;
    const outputs = cell.outputs.map(
      (output): NotebookOutput =>
        output.kind === 'markdown' && tooMuch(output.text)
          ? { kind: 'text', text: output.text }
          : output,
    );
    return { ...cell, outputs };
  });
}

interface Place {
  jobId: string;
  path: string;
  onOpenFile: (path: string) => void;
}

function OutputImage({ url, vector }: { url: string; vector: boolean }) {
  const t = useT();
  const [failed, setFailed] = useState(false);
  if (failed) return <p className="text-[12px] text-secondary">{t('notebook.imageFailed')}</p>;
  if (vector)
    return (
      <div className="relative">
        {/* Gives the frame, which cannot say how tall its drawing is, the height it takes. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={emptyDrawing(url)} alt="" className="invisible h-auto max-w-full" />
        <DrawingFrame
          url={url}
          name={t('notebook.outputImage')}
          layout="flow"
          onError={() => setFailed(true)}
          className="absolute inset-0 h-full w-full"
        />
      </div>
    );
  return (
    // Bytes of the notebook itself, on the white a plot is drawn for.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={url}
      alt={t('notebook.outputImage')}
      onError={() => setFailed(true)}
      className="max-w-full rounded bg-white dark:bg-white"
    />
  );
}

function Output({ output, place }: { output: NotebookOutput; place: Place }) {
  const t = useT();
  if (output.kind === 'image')
    return <OutputImage key={output.url} url={output.url} vector={output.vector} />;
  if (output.kind === 'markdown')
    return <WorkspaceMarkdown {...place} text={output.text} className="" />;
  if (output.kind === 'hidden')
    return (
      <p className="text-[12px] text-secondary">
        {t(output.what === 'html' ? 'notebook.htmlHidden' : 'notebook.otherHidden')}
      </p>
    );
  return (
    <CodeBox
      label={t(output.error ? 'notebook.error' : 'notebook.output')}
      // Columns printed as text line up only while their lines stay whole.
      className={`!whitespace-pre ${output.error ? 'border-status-error/50' : ''}`}
    >
      {output.text}
    </CodeBox>
  );
}

function CodeCell({
  cell,
  language,
  place,
}: {
  cell: Extract<NotebookCell, { kind: 'code' }>;
  language: string;
  place: Place;
}) {
  const { locale, t } = useLocale();
  const [drawn, setDrawn] = useState(DRAWN_OUTPUTS);
  const outputs = useRef<HTMLDivElement>(null);
  const more = Math.min(cell.outputs.length - drawn, DRAWN_OUTPUTS);
  const lines = useMemo(() => highlightFence(cell.source, language), [cell.source, language]);
  return (
    <div className="space-y-2">
      {cell.source.trim() ? (
        <div className="flex rounded-md border border-border bg-surface-muted font-mono text-[12px] leading-[1.7]">
          {cell.count === null ? null : (
            <span
              title={t('notebook.ran', { number: cell.count })}
              className="shrink-0 select-none py-2 pl-2.5 text-muted"
            >
              [{cell.count}]
            </span>
          )}
          <pre
            tabIndex={0}
            role="group"
            aria-label={t('notebook.code')}
            className="ui-focus-ring min-w-0 flex-1 overflow-x-auto px-2.5 py-2 -outline-offset-2"
          >
            <code>
              {lines.slice(0, MAX_PREVIEW_LINES).map((tokens, index) => (
                <span key={index} className="block min-w-max">
                  {tokens.length ? <TokenLine tokens={tokens} /> : ' '}
                </span>
              ))}
            </code>
          </pre>
        </div>
      ) : null}
      {lines.length > MAX_PREVIEW_LINES ? <PreviewLimit /> : null}
      <div ref={outputs} className="space-y-2">
        {cell.outputs.slice(0, drawn).map((output, index) => (
          <div key={index}>
            <Output output={output} place={place} />
          </div>
        ))}
      </div>
      {more > 0 ? (
        <ShowMore list={outputs} onClick={() => setDrawn(drawn + DRAWN_OUTPUTS)}>
          {t(more === 1 ? 'notebook.showMoreOutputs.one' : 'notebook.showMoreOutputs.other', {
            count: more.toLocaleString(LOCALE_HTML_LANG[locale]),
          })}
        </ShowMore>
      ) : null}
    </div>
  );
}

function CellView({
  cell,
  language,
  jobId,
  path,
  onOpenFile,
}: Place & { cell: NotebookCell; language: string }) {
  const place = { jobId, path, onOpenFile };
  if (cell.kind === 'markdown')
    return (
      <WorkspaceMarkdown
        {...place}
        text={cell.source}
        attachments={cell.attachments}
        className=""
      />
    );
  if (cell.kind === 'raw')
    return (
      <div className="whitespace-pre-wrap break-words font-mono text-[12px] leading-[1.7] text-secondary">
        {cell.source}
      </div>
    );
  return <CodeCell cell={cell} language={language} place={place} />;
}

// Drawing more cells leaves the ones already there alone.
const Cell = memo(CellView);

/** A notebook as it was saved. Nothing in it runs. */
export function WorkspaceNotebook({ notebook, ...place }: Place & { notebook: Notebook }) {
  const { locale, t } = useLocale();
  const [drawn, setDrawn] = useState(DRAWN_CELLS);
  const cells = useRef<HTMLDivElement>(null);
  const shown = useMemo(() => drawable(notebook.cells), [notebook.cells]);
  const more = Math.min(notebook.cells.length - drawn, DRAWN_CELLS);
  if (!notebook.cells.length)
    return <p className="px-6 py-16 text-center text-sm text-secondary">{t('notebook.empty')}</p>;
  return (
    <div className="mx-auto max-w-[60rem] px-4 py-4">
      {/* A link in one cell may lead to a heading in another. */}
      <div ref={cells} data-document-links="" className="space-y-5">
        {shown.slice(0, drawn).map((cell, index) => (
          <div key={index}>
            <Cell cell={cell} language={notebook.language} {...place} />
          </div>
        ))}
      </div>
      {more > 0 ? (
        <ShowMore
          look="button"
          list={cells}
          onClick={() => setDrawn(drawn + DRAWN_CELLS)}
          className="mt-5"
        >
          {t(more === 1 ? 'notebook.showMore.one' : 'notebook.showMore.other', {
            count: more.toLocaleString(LOCALE_HTML_LANG[locale]),
          })}
        </ShowMore>
      ) : null}
    </div>
  );
}
