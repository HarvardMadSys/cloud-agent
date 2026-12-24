import { imageDataUrl, svgDataUrl } from './imageData';

export type NotebookOutput =
  | { kind: 'text'; text: string; error?: true }
  | { kind: 'markdown'; text: string }
  | { kind: 'image'; url: string; vector: boolean }
  /** `html` also stands for JavaScript: neither ever runs here. */
  | { kind: 'hidden'; what: 'html' | 'other' };

export type NotebookCell =
  | { kind: 'markdown'; source: string }
  | { kind: 'raw'; source: string }
  | { kind: 'code'; source: string; count: number | null; outputs: NotebookOutput[] };

export interface Notebook {
  /** A name `highlightFence` may know. */
  language: string;
  cells: NotebookCell[];
}

type Fields = Record<string, unknown>;

const isFields = (value: unknown): value is Fields =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const fields = (value: unknown): Fields => (isFields(value) ? value : {});
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

/** A notebook keeps a text as one string or as a list of its lines. */
function textOf(value: unknown): string {
  if (typeof value === 'string') return value;
  return list(value)
    .filter((part) => typeof part === 'string')
    .join('');
}

const TERMINAL_CODE = /\u001b(?:\[[0-?]*[ -/]*[@-~]|\][^\u0007\u001b]*(?:\u0007|\u001b\\))/g;

/** What a terminal would show: no colour codes, and only the last state of a progress bar. */
function terminalText(text: string): string {
  return text
    .replace(TERMINAL_CODE, '')
    .replace(/\r+\n/g, '\n')
    .split('\n')
    .map((line) => {
      const shown = line.replace(/\r+$/, '');
      return shown.slice(shown.lastIndexOf('\r') + 1);
    })
    .join('\n')
    .replace(/\n+$/, '');
}

/** What Python prints for an object that has nothing to say in text. */
const BARE_OBJECT = /^<[\w.]+(?: object)?(?: at 0x[\da-f]+)?>$/i;

const RASTER_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];

/** The richest form of one output that is safe to show. */
function displayed(data: Fields): NotebookOutput | null {
  for (const type of RASTER_TYPES) {
    const url = imageDataUrl(type, textOf(data[type]));
    if (url) return { kind: 'image', url, vector: false };
  }
  const svg = textOf(data['image/svg+xml']);
  if (svg) return { kind: 'image', url: svgDataUrl(svg), vector: true };
  const markdown = textOf(data['text/markdown']);
  if (markdown) return { kind: 'markdown', text: markdown };
  const active = 'text/html' in data || 'application/javascript' in data;
  const text = terminalText(textOf(data['text/plain']) || textOf(data['text/latex']));
  if (text && !(active && BARE_OBJECT.test(text.trim()))) return { kind: 'text', text };
  if (active) return { kind: 'hidden', what: 'html' };
  return Object.keys(data).length ? { kind: 'hidden', what: 'other' } : null;
}

function outputsOf(value: unknown): NotebookOutput[] {
  const outputs: NotebookOutput[] = [];
  // A long print arrives in pieces, which may cut a line or a colour code in two.
  let printed = '';
  let printedTo: unknown;
  const endStream = () => {
    const text = terminalText(printed);
    if (text) outputs.push({ kind: 'text', text });
    printed = '';
  };
  for (const output of list(value).filter(isFields)) {
    if (output.output_type === 'stream') {
      if (printedTo !== output.name) endStream();
      printedTo = output.name;
      printed += textOf(output.text);
      continue;
    }
    endStream();
    if (output.output_type === 'error') {
      const trace = list(output.traceback)
        .filter((line) => typeof line === 'string')
        .join('\n');
      const text = trace || `${textOf(output.ename)}: ${textOf(output.evalue)}`;
      outputs.push({ kind: 'text', text: terminalText(text), error: true });
      continue;
    }
    const shown = displayed(fields(output.data));
    if (shown) outputs.push(shown);
  }
  endStream();
  return outputs;
}

function cellOf(cell: Fields): NotebookCell {
  const source = textOf(cell.source);
  if (cell.cell_type === 'markdown') return { kind: 'markdown', source };
  if (cell.cell_type !== 'code') return { kind: 'raw', source };
  return {
    kind: 'code',
    source,
    count: typeof cell.execution_count === 'number' ? cell.execution_count : null,
    outputs: outputsOf(cell.outputs),
  };
}

/** A notebook of format 4, which Jupyter has written since 2015, or null for any other text. */
export function parseNotebook(text: string): Notebook | null {
  let document: unknown;
  try {
    document = JSON.parse(text);
  } catch {
    return null;
  }
  if (!isFields(document) || document.nbformat !== 4 || !Array.isArray(document.cells)) return null;
  const metadata = fields(document.metadata);
  const language =
    textOf(fields(metadata.language_info).name) || textOf(fields(metadata.kernelspec).language);
  return {
    language: language || 'python',
    cells: document.cells
      .filter(isFields)
      .map(cellOf)
      .filter((cell) => cell.source.trim() || (cell.kind === 'code' && cell.outputs.length)),
  };
}
