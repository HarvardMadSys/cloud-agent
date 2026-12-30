/**
 * One CSV cell. Text a spreadsheet would run as a formula gets a leading `'`: users type the names
 * and reasons in these files, and opening one must not run them.
 */
function csvCell(value: unknown): string {
  if (value === null || value === undefined) return '';
  let text = typeof value === 'object' ? JSON.stringify(value) : String(value);
  if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

/** A byte-order mark first, so a spreadsheet reads non-English names as UTF-8. */
export function csvFile(lines: unknown[][]): string {
  return `\uFEFF${lines.map((line) => line.map(csvCell).join(',')).join('\r\n')}\r\n`;
}
