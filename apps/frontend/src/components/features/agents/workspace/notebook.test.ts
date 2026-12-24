import { describe, expect, it } from 'vitest';

import { svgHasWidth } from './imageData';
import { parseNotebook, type NotebookOutput } from './notebook';

const notebook = (cells: unknown[], metadata: unknown = {}) =>
  parseNotebook(JSON.stringify({ nbformat: 4, metadata, cells }));

function outputs(...given: unknown[]): NotebookOutput[] {
  const cell = notebook([{ cell_type: 'code', source: 'x', outputs: given }])?.cells[0];
  return cell?.kind === 'code' ? cell.outputs : [];
}
const display = (data: unknown) => ({ output_type: 'display_data', data });

describe('reading a notebook', () => {
  it('keeps the cells in order, their text whole or in lines', () => {
    expect(
      notebook(
        [
          { cell_type: 'markdown', source: ['# A\n', 'b'] },
          { cell_type: 'code', source: 'x = 1', execution_count: 3, outputs: [] },
          { cell_type: 'raw', source: 'as is' },
          { cell_type: 'code', source: '', execution_count: null, outputs: [] },
        ],
        { language_info: { name: 'R' } },
      ),
    ).toEqual({
      language: 'R',
      cells: [
        { kind: 'markdown', source: '# A\nb' },
        { kind: 'code', source: 'x = 1', count: 3, outputs: [] },
        { kind: 'raw', source: 'as is' },
      ],
    });
  });

  it('is none for other JSON, for older formats and for no JSON', () => {
    expect(parseNotebook('{"cells":')).toBeNull();
    expect(parseNotebook('[]')).toBeNull();
    expect(parseNotebook('null')).toBeNull();
    expect(parseNotebook('{"nbformat":4}')).toBeNull();
    expect(parseNotebook('{"nbformat":3,"worksheets":[],"cells":[]}')).toBeNull();
  });

  it('survives fields of the wrong type', () => {
    expect(
      notebook([
        null,
        7,
        { cell_type: 'code', source: { a: 1 }, outputs: 'x' },
        { cell_type: 'code', source: ['a', 5], execution_count: '1', outputs: [null, {}, 3] },
      ])?.cells,
    ).toEqual([{ kind: 'code', source: 'a', count: null, outputs: [] }]);
  });

  it('joins what one stream printed, without colours or the past of a progress bar', () => {
    const stream = (name: string, text: string) => ({ output_type: 'stream', name, text });
    expect(
      outputs(
        stream('stdout', 'one\u001b['),
        stream('stdout', '31mtwo\u001b[0m\r\n 10%\r 100%\r\n'),
        stream('stderr', 'warned\n'),
        stream('stdout', ''),
      ),
    ).toEqual([
      { kind: 'text', text: 'onetwo\n 100%' },
      { kind: 'text', text: 'warned' },
    ]);
  });

  it('shows a traceback as an error', () => {
    expect(
      outputs(
        {
          output_type: 'error',
          ename: 'E',
          evalue: 'v',
          traceback: ['\u001b[0;31mE\u001b[0m', 'v'],
        },
        { output_type: 'error', ename: 'E', evalue: 'v', traceback: [] },
      ),
    ).toEqual([
      { kind: 'text', text: 'E\nv', error: true },
      { kind: 'text', text: 'E: v', error: true },
    ]);
  });

  it('takes a picture before its text, and refuses one that is not base64', () => {
    expect(
      outputs(
        display({ 'image/png': 'aGk=\n', 'text/plain': '<Figure>' }),
        display({ 'image/svg+xml': ['<svg>', '\ud800</svg>'] }),
        display({ 'image/png': '"onerror=x', 'text/plain': 'text' }),
      ),
    ).toEqual([
      { kind: 'image', url: 'data:image/png;base64,aGk=', vector: false },
      {
        kind: 'image',
        url: `data:image/svg+xml;charset=utf-8,${encodeURIComponent('<svg>\ufffd</svg>')}`,
        vector: true,
      },
      { kind: 'text', text: 'text' },
    ]);
  });

  it('shows the text of an HTML output, and says so where there is none', () => {
    expect(
      outputs(
        display({ 'text/html': '<table>', 'text/plain': '   a\n0  1' }),
        display({ 'text/html': '<div>', 'text/plain': '<folium.folium.Map at 0x7f1>' }),
        display({ 'application/javascript': 'alert(1)' }),
        display({ 'application/x-other': {} }),
        display({}),
      ),
    ).toEqual([
      { kind: 'text', text: '   a\n0  1' },
      { kind: 'hidden', what: 'html' },
      { kind: 'hidden', what: 'html' },
      { kind: 'hidden', what: 'other' },
    ]);
  });
});

it('reads hostile runs of one mark without stalling', () => {
  const run = 250_000;
  const started = performance.now();
  outputs(
    { output_type: 'stream', name: 'stdout', text: `${'\r'.repeat(run)}x` },
    { output_type: 'stream', name: 'stderr', text: `${'\n'.repeat(run)}x` },
  );
  svgHasWidth('<svg '.repeat(run / 5));
  // Quadratic patterns took over twenty seconds each.
  expect(performance.now() - started).toBeLessThan(3000);
});

it('keeps the pictures pasted into a Markdown cell', () => {
  expect(
    notebook([
      {
        cell_type: 'markdown',
        source: '![a](attachment:a.png)',
        attachments: { 'a.png': { 'image/png': 'aGk=' }, 'b.html': { 'text/html': 'x' } },
      },
    ])?.cells[0],
  ).toMatchObject({ attachments: new Map([['a.png', 'data:image/png;base64,aGk=']]) });
});

it('knows a drawing with a width of its own', () => {
  expect(svgHasWidth('<?xml?><svg xmlns="x" width="460.8pt" height="1">')).toBe(true);
  expect(svgHasWidth('<svg viewBox="0 0 1 1"><rect width="5"/></svg>')).toBe(false);
  expect(svgHasWidth('<svg width="100%" stroke-width="2">')).toBe(false);
});
