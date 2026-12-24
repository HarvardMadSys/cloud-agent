import type { AgentJobFileApi } from '@/lib/api/agents';

import { parseDelimited, type DelimitedTable } from './delimitedTable';
import { svgDataUrl, svgHasWidth } from './imageData';
import { parseNotebook, type Notebook } from './notebook';

/** How a text file is shown when it is more than text. Its text is always there as its source. */
export type FilePreview =
  | { kind: 'markdown' }
  | { kind: 'svg'; url: string; fill: boolean }
  | { kind: 'table'; table: DelimitedTable }
  | { kind: 'notebook'; notebook: Notebook };

/** By the file's name, as GitHub does, and only if its text is what the name says. */
export function filePreviewOf(file: AgentJobFileApi): FilePreview | null {
  const { content, path } = file;
  if (file.binary || content == null) return null;
  if (/\.(?:md|markdown|mdown|mkdn?)$/i.test(path)) return { kind: 'markdown' };
  if (/\.svg$/i.test(path) && content.trim()) {
    const url = svgDataUrl(content);
    return url ? { kind: 'svg', url, fill: !svgHasWidth(content) } : null;
  }
  if (/\.[ct]sv$/i.test(path)) {
    const table = parseDelimited(content, path);
    return table && { kind: 'table', table };
  }
  if (/\.ipynb$/i.test(path)) {
    const notebook = parseNotebook(content);
    return notebook && { kind: 'notebook', notebook };
  }
  return null;
}
