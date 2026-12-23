import { describe, expect, it } from 'vitest';

import { isSafeUploadPath, isUploadNameTooLong, uploadPathFor } from './attachmentPath';
import { formatBytes } from './attachmentLimits';

const MAX = 512;

describe('isSafeUploadPath', () => {
  it.each(['a.txt', 'specs/api.md', 'a/b/c/d.png', '空格 和中文.md', 'dot.in.name.tar.gz'])(
    'accepts the ordinary relative path %s',
    (path) => {
      expect(isSafeUploadPath(path, MAX)).toBe(true);
    },
  );

  it.each([
    '../escape.txt',
    'a/../../escape.txt',
    '/absolute.txt',
    'C:/windows.txt',
    'C:\\windows.txt',
    '.git/config',
    'a/.GIT/config',
    'a//b.txt',
    './relative.txt',
    'back\\slash.txt',
    '',
    'a\nb.txt',
    'a\rb.txt',
    'tab\tname.txt',
    '   ',
  ])('refuses %s', (path) => {
    expect(isSafeUploadPath(path, MAX)).toBe(false);
  });

  it.each([' report.csv ', 'notes.txt ', ' specs/api.md '])(
    'accepts %s with its surrounding whitespace intact',
    (path) => {
      expect(isSafeUploadPath(path, MAX)).toBe(true);
    },
  );

  it('refuses a path longer than the server will accept', () => {
    const longest = `${'a/'.repeat(MAX / 2 - 1)}bc`;
    expect(longest).toHaveLength(MAX);
    expect(isSafeUploadPath(longest, MAX)).toBe(true);
    expect(isSafeUploadPath(`${longest}d`, MAX)).toBe(false);
  });

  it.each(['a'.repeat(255), '文'.repeat(85), `docs/${'文'.repeat(85)}/${'b'.repeat(255)}`])(
    'accepts names as long as the sandbox can write (%#)',
    (path) => {
      expect(isUploadNameTooLong(path)).toBe(false);
      expect(isSafeUploadPath(path, MAX)).toBe(true);
    },
  );

  // Counted in bytes: macOS and Windows store the second and third, the sandbox does not.
  it.each(['a'.repeat(256), `${'文'.repeat(86)}.pdf`, `${'文'.repeat(86)}/notes.md`])(
    'refuses a file or folder name the sandbox cannot write (%#)',
    (path) => {
      expect(isUploadNameTooLong(path)).toBe(true);
      expect(isSafeUploadPath(path, MAX)).toBe(false);
    },
  );
});

describe('uploadPathFor', () => {
  function file(name: string, relative?: string): File {
    const made = new File(['x'], name);
    if (relative !== undefined) {
      Object.defineProperty(made, 'webkitRelativePath', { value: relative });
    }
    return made;
  }

  it('uses the bare name when a single file was picked', () => {
    expect(uploadPathFor(file('notes.md'))).toBe('notes.md');
  });

  it('keeps a folder upload’s own structure', () => {
    expect(uploadPathFor(file('api.md', 'specs/api.md'))).toBe('specs/api.md');
  });

  it('treats an empty relative path as no relative path', () => {
    expect(uploadPathFor(file('notes.md', ''))).toBe('notes.md');
  });

  it('drops the leading ./ some browsers emit, and nothing else', () => {
    expect(uploadPathFor(file('api.md', './specs/api.md'))).toBe('specs/api.md');
    expect(uploadPathFor(file('api.md', '../specs/api.md'))).toBe('../specs/api.md');
  });
});

describe('formatBytes', () => {
  it('reads the way a file size is written', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2 KB');
    expect(formatBytes(1887436)).toBe('1.8 MB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5 MB');
    expect(formatBytes(20 * 1024 * 1024)).toBe('20 MB');
  });
});
