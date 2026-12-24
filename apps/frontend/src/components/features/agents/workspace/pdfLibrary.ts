// PDF.js and the files it may need. Only `WorkspacePdf` imports this module, when a PDF is opened.
//
// The legacy build has what phones a few years old lack. The library parses the file in a worker,
// and nothing here starts its scripting: a document's own JavaScript is never run.

import {
  getDocument,
  GlobalWorkerOptions,
  type PDFDocumentLoadingTask,
} from 'pdfjs-dist/legacy/build/pdf.mjs';

GlobalWorkerOptions.workerSrc = new URL(
  'pdfjs-dist/legacy/build/pdf.worker.min.mjs',
  import.meta.url,
).toString();

/**
 * Where the build put a file of the library: character maps, common fonts, image decoders.
 * `next.config.js` keeps each a file, and the lists of their addresses load on first use.
 */
async function dataUrl(kind: string, filename: string): Promise<string | null> {
  const [, name, extension] = /^([\w-]+)\.(\w+)$/.exec(filename) ?? [];
  const loaders: Record<string, () => Promise<{ default: string }>> = {
    'cMapUrl.bcmap': () => import(/* webpackMode: "lazy-once" */ `pdfjs-dist/cmaps/${name}.bcmap`),
    'standardFontDataUrl.pfb': () =>
      import(/* webpackMode: "lazy-once" */ `pdfjs-dist/standard_fonts/${name}.pfb`),
    'standardFontDataUrl.ttf': () =>
      import(/* webpackMode: "lazy-once" */ `pdfjs-dist/standard_fonts/${name}.ttf`),
    'wasmUrl.wasm': () => import(/* webpackMode: "lazy-once" */ `pdfjs-dist/wasm/${name}.wasm`),
  };
  const load = loaders[`${kind}.${extension}`];
  return load ? (await load()).default : null;
}

class BuiltDataFactory {
  async fetch({ kind, filename }: { kind: string; filename: string }): Promise<Uint8Array> {
    const url = await dataUrl(kind, filename);
    const response = url && (await fetch(url));
    if (!response || !response.ok) throw new Error(`No ${filename} for this PDF`);
    return new Uint8Array(await response.arrayBuffer());
  }
}

/** Takes the bytes over: the buffer is empty afterwards. */
export function openPdf(data: Uint8Array): PDFDocumentLoadingTask {
  return getDocument({
    data,
    BinaryDataFactory: BuiltDataFactory,
    useWorkerFetch: false,
    enableXfa: false,
    // A picture past this is left out: its pixels alone would take 400 MB.
    maxImageSize: 100_000_000,
    verbosity: 0,
  });
}
