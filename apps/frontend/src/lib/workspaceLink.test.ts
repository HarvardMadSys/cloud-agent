import { describe, expect, it } from 'vitest';
import { workspaceLinkPath } from './workspaceLink';

describe('workspace file links', () => {
  it('resolves the paths of files in the sandbox', () => {
    for (const [href, path] of [
      ['/workspace/src/app.ts:12', 'src/app.ts'],
      ['file:///workspace/docs/readme.md#L3', 'docs/readme.md'],
      ['./src/app.ts', 'src/app.ts'],
      ['README.md', 'README.md'],
      ['Dockerfile', 'Dockerfile'],
      ['/workspace/bin/tool', 'bin/tool'],
      ['docs/My%20Report.md', 'docs/My Report.md'],
    ]) {
      expect.soft(workspaceLinkPath(href), href).toBe(path);
    }
  });

  it('reads no other address, and no path outside the workspace, as a workspace file', () => {
    for (const href of [
      'https://example.org/src/app.ts',
      '//example.org/app.ts',
      'javascript:alert(1)',
      'data:text/html;base64,PHNjcmlwdD4=',
      'file:///etc/passwd',
      '/etc/passwd',
      'src/../../etc/passwd',
      'src/%2e%2e/password.txt',
      'src/%252e%252e/password.txt',
      'src\\..\\password.txt',
      'src/%00file.ts',
      '#summary',
      'dashboard',
      'README.md ',
      'src/file%broken.ts',
    ]) {
      expect.soft(workspaceLinkPath(href), href).toBeNull();
    }
  });
});
