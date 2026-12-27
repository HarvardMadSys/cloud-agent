import page from 'vscode-extension-host.html';

/** The frame that VS Code starts its extensions' worker in, under `extensionHostPolicy`. */
export function GET() {
  return new Response(page, { headers: { 'Content-Type': 'text/html; charset=utf-8' } });
}
