/** How many of the last lines are shown at most. */
const OUTPUT_LINES = 3;

/** A terminal's escape sequences, such as colours, which a browser would show as text. */
const ESCAPES = new RegExp(`${String.fromCharCode(27)}\\[[0-?]*[ -/]*[@-~]`, 'g');

export function latestOutputLines(output: string, count = OUTPUT_LINES): string[] {
  const lines = output
    .replace(ESCAPES, '')
    .split('\n')
    // A line ends in "\r" before "\n" (CRLF) and before a redraw; the text after the last other
    // "\r" is what the terminal shows.
    .map((line) => line.replace(/\r+$/, ''))
    .map((line) => line.slice(line.lastIndexOf('\r') + 1));
  while (lines.length > 0 && !lines[lines.length - 1].trim()) lines.pop();
  return lines.slice(-count);
}
