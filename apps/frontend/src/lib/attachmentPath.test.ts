import { describe, expect, it } from 'vitest';

import { isSafeUploadPath, isUploadNameTooLong, uploadPathFor } from './attachmentPath';
import { formatBytes } from './attachmentLimits';

const MAX = 512;

describe('isSafeUploadPath', () => {
  it('accepts ordinary relative paths', () => {
    for (const path of [
      'a.txt',
      'specs/api.md',
      'a/b/c/d.png',
      '空格 和中文.md',
      'dot.in.name.tar.gz',
    ]) {
      expect.soft(isSafeUploadPath(path, MAX), path).toBe(true);
    }
  });

  it('refuses a path that is absolute, leaves its folder, names .git, or holds an odd character', () => {
    for (const path of [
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
    ]) {
      expect.soft(isSafeUploadPath(path, MAX), JSON.stringify(path)).toBe(false);
    }
  });

  it('accepts surrounding whitespace, and leaves it', () => {
    for (const path of [' report.csv ', 'notes.txt ', ' specs/api.md ']) {
      expect.soft(isSafeUploadPath(path, MAX), path).toBe(true);
    }
  });

  it('refuses a path longer than the server will accept', () => {
    const longest = `${'a/'.repeat(MAX / 2 - 1)}bc`;
    expect(longest).toHaveLength(MAX);
    expect(isSafeUploadPath(longest, MAX)).toBe(true);
    expect(isSafeUploadPath(`${longest}d`, MAX)).toBe(false);
  });

  it('accepts names as long as the sandbox can write', () => {
    for (const path of [
      'a'.repeat(255),
      '文'.repeat(85),
      `docs/${'文'.repeat(85)}/${'b'.repeat(255)}`,
    ]) {
      expect.soft(isUploadNameTooLong(path), path).toBe(false);
      expect.soft(isSafeUploadPath(path, MAX), path).toBe(true);
    }
  });

  // Counted in bytes: macOS and Windows store the second and third, the sandbox does not.
  it('refuses a file or folder name the sandbox cannot write', () => {
    for (const path of ['a'.repeat(256), `${'文'.repeat(86)}.pdf`, `${'文'.repeat(86)}/notes.md`]) {
      expect.soft(isUploadNameTooLong(path), path).toBe(true);
      expect.soft(isSafeUploadPath(path, MAX), path).toBe(false);
    }
  });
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
