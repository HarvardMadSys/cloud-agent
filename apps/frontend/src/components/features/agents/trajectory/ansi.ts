// eslint-disable-next-line no-control-regex
const ANSI_PATTERN = /[\u001b\u009b][[()#;?]*(?:[0-9]{1,4}(?:;[0-9]{0,4})*)?[0-9A-ORZcf-nqry=><]/g;

export function stripAnsi(text: string): { text: string; stripped: boolean } {
  const plain = text.replace(ANSI_PATTERN, '');
  return { text: plain, stripped: plain !== text };
}
