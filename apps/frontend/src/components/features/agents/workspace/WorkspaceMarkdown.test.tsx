// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/agents', () => ({ getAgentJobImage: vi.fn() }));

import { getAgentJobImage } from '@/lib/api/agents';
import { stubNearView } from '@/lib/nearViewTestSupport';
import {
  WorkspaceMarkdown,
  documentLinkPath,
  documentLinkTarget,
  headingSlug,
} from './WorkspaceMarkdown';

const openFile = vi.fn<(path: string) => void>();
const scrolled: Element[] = [];
const { createObjectURL, revokeObjectURL } = URL;
const { scrollIntoView } = Element.prototype;

function renderDocument(text: string, path = 'docs/README.md') {
  return render(<WorkspaceMarkdown jobId="job-1" path={path} text={text} onOpenFile={openFile} />);
}

beforeEach(() => {
  openFile.mockReset();
  scrolled.length = 0;
  vi.mocked(getAgentJobImage).mockReset();
  URL.createObjectURL = vi.fn(() => 'blob:document-image');
  URL.revokeObjectURL = vi.fn();
  // jsdom lays nothing out, so it has no scrollIntoView of its own.
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this);
  };
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  URL.createObjectURL = createObjectURL;
  URL.revokeObjectURL = revokeObjectURL;
  Element.prototype.scrollIntoView = scrollIntoView;
});

describe('links in a workspace document', () => {
  it('reads a relative link from the folder of the document, as GitHub does', () => {
    expect(documentLinkPath('docs/README.md', 'guide.md')).toBe('docs/guide.md');
    expect(documentLinkPath('docs/README.md', './a/./b.md')).toBe('docs/a/b.md');
    expect(documentLinkPath('docs/README.md', '../src/app.ts?plain=1#L3')).toBe('src/app.ts');
    expect(documentLinkPath('docs/deep/x.md', '/LICENSE')).toBe('LICENSE');
    expect(documentLinkPath('README.md', 'my%20notes.md')).toBe('my notes.md');
    expect(documentLinkPath('docs/README.md', '/workspace/src/app.ts')).toBe('src/app.ts');
  });

  it('refuses a link that leaves the repository or is no plain path', () => {
    expect(documentLinkPath('docs/README.md', '../../outside.md')).toBeNull();
    expect(documentLinkPath('README.md', '..')).toBeNull();
    expect(documentLinkPath('README.md', ' padded.md')).toBeNull();
    expect(documentLinkPath('README.md', 'back\\slash.md')).toBeNull();
    expect(documentLinkPath('README.md', 'broken%zz.md')).toBeNull();
    expect(documentLinkPath('README.md', 'line%0Abreak.md')).toBeNull();
    expect(documentLinkPath('README.md', '/workspace/a%2520b.md')).toBeNull();
    expect(documentLinkPath('README.md', `${'a/'.repeat(600)}x.md`)).toBeNull();
  });

  it('tells a place in the document from a file and a page elsewhere', () => {
    expect(documentLinkTarget('README.md', '#usage')).toEqual({
      kind: 'anchor',
      fragment: 'usage',
    });
    expect(documentLinkTarget('README.md', '#')).toBeNull();
    expect(documentLinkTarget('docs/README.md', 'setup.md#install')).toEqual({
      kind: 'file',
      path: 'docs/setup.md',
    });
    expect(documentLinkTarget('docs/README.md', 'file:///workspace/src/app.ts')).toEqual({
      kind: 'file',
      path: 'src/app.ts',
    });
    expect(documentLinkTarget('README.md', 'https://example.com/a?b=1')).toEqual({
      kind: 'external',
      href: 'https://example.com/a?b=1',
    });
    expect(documentLinkTarget('README.md', 'mailto:team@example.com')).toEqual({
      kind: 'external',
      href: 'mailto:team@example.com',
    });
    expect(documentLinkTarget('README.md', 'javascript:alert(1)')).toBeNull();
    expect(documentLinkTarget('README.md', 'data:text/html,<p>hi</p>')).toBeNull();
    expect(documentLinkTarget('README.md', 'file:///etc/passwd')).toBeNull();
  });

  it('names a heading the way GitHub anchors it', () => {
    expect(headingSlug('Hello, World!')).toBe('hello-world');
    expect(headingSlug('API v2 — Overview')).toBe('api-v2--overview');
    expect(headingSlug('snake_case & kebab-case')).toBe('snake_case--kebab-case');
    expect(headingSlug('🚀 Launch')).toBe('-launch');
    expect(headingSlug('安装 指南')).toBe('安装-指南');
  });
});

describe('workspace document', () => {
  it('renders headings with GitHub anchors, numbering repeats, and never as page ids', () => {
    renderDocument('# Setup\n\n## Setup\n\n### Setup *again*\n\n#### Setup');

    const first = screen.getByRole('heading', { level: 1, name: 'Setup' });
    expect(first).toHaveAttribute('data-slug', 'setup');
    expect(first).not.toHaveAttribute('id');
    expect(screen.getByRole('heading', { level: 2, name: 'Setup' })).toHaveAttribute(
      'data-slug',
      'setup-1',
    );
    expect(screen.getByRole('heading', { level: 3, name: 'Setup again' })).toHaveAttribute(
      'data-slug',
      'setup-again',
    );
    expect(screen.getByRole('heading', { level: 4, name: 'Setup' })).toHaveAttribute(
      'data-slug',
      'setup-2',
    );
  });

  it('renders tables with their alignment, task lists and highlighted fences', () => {
    const { container } = renderDocument(
      [
        '| Name | Count |',
        '| :--- | ----: |',
        '| apples | 12 |',
        '',
        '- [x] shipped',
        '- [ ] reviewed',
        '',
        '```ts',
        'const answer = 42;',
        '```',
        '',
        'Run `make check` first.',
      ].join('\n'),
    );

    const table = screen.getByRole('table');
    expect(within(table).getByRole('columnheader', { name: 'Count' })).toHaveStyle({
      textAlign: 'right',
    });
    expect(within(table).getByRole('cell', { name: '12' })).toHaveStyle({ textAlign: 'right' });

    const boxes = screen.getAllByRole('checkbox');
    expect(boxes).toHaveLength(2);
    expect(boxes[0]).toBeChecked();
    expect(boxes[1]).not.toBeChecked();
    for (const box of boxes) expect(box).toBeDisabled();

    const fence = container.querySelector('pre > code.language-ts');
    expect(fence).toHaveTextContent('const answer = 42;');
    expect(fence?.querySelector('span')).not.toBeNull();
    expect(screen.getByText('make check').closest('pre')).toBeNull();
  });

  it('moves to a heading or footnote in the document without leaving the page', () => {
    renderDocument(
      [
        '[Read the setup](#setup) or [the other one](#SETUP-1).',
        '',
        'A claim.[^why]',
        '',
        '# Setup',
        '',
        '# Setup',
        '',
        '[^why]: The reason.',
      ].join('\n'),
    );
    const [first, second] = screen.getAllByRole('heading', { level: 1, name: 'Setup' });

    expect(fireEvent.click(screen.getByRole('link', { name: 'Read the setup' }))).toBe(false);
    expect(scrolled).toEqual([first]);

    fireEvent.click(screen.getByRole('link', { name: 'the other one' }));
    expect(scrolled).toEqual([first, second]);

    fireEvent.click(screen.getByRole('link', { name: '1' }));
    expect(scrolled[2]).toHaveTextContent('The reason.');
    fireEvent.click(screen.getByRole('link', { name: 'Back to reference 1' }));
    expect(scrolled[3]).toBe(screen.getByRole('link', { name: '1' }));
  });

  it('opens a relative link as a workspace file, and a page in a new tab', () => {
    renderDocument(
      [
        '[Guide](../guide.md) · [App](/workspace/src/app.ts) · [Site](https://example.com/docs)',
        '',
        '[Run](javascript:alert(1)) · [Outside](../../../etc/passwd)',
      ].join('\n'),
    );

    const guide = screen.getByRole('button', { name: 'Guide' });
    expect(guide).toHaveAttribute('title', 'guide.md');
    fireEvent.click(guide);
    fireEvent.click(screen.getByRole('button', { name: 'App' }));
    expect(openFile.mock.calls).toEqual([['guide.md'], ['src/app.ts']]);

    const site = screen.getByRole('link', { name: 'Site' });
    expect(site).toHaveAttribute('href', 'https://example.com/docs');
    expect(site).toHaveAttribute('target', '_blank');
    expect(site).toHaveAttribute('rel', 'noopener noreferrer');

    expect(screen.getByText('Run').closest('a, button')).toBeNull();
    expect(screen.getByText('Outside').closest('a, button')).toBeNull();
  });

  it('shows a repository image through the workspace and never fetches one from elsewhere', async () => {
    vi.mocked(getAgentJobImage).mockResolvedValue(new Blob(['png'], { type: 'image/png' }));
    renderDocument(
      '![Flow](images/flow.png)\n\n![Badge](https://img.shields.io/badge/ci-passing-green.png)',
    );

    expect(await screen.findByRole('img', { name: 'Flow' })).toHaveAttribute(
      'src',
      'blob:document-image',
    );
    expect(getAgentJobImage).toHaveBeenCalledTimes(1);
    expect(getAgentJobImage).toHaveBeenCalledWith(
      'job-1',
      'docs/images/flow.png',
      expect.any(AbortSignal),
    );
    expect(screen.queryByRole('img', { name: 'Badge' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Image: Badge' })).toHaveAttribute(
      'href',
      'https://img.shields.io/badge/ci-passing-green.png',
    );
  });

  it('reads a repository image only once its place comes near the view', async () => {
    const bringNear = stubNearView();
    vi.mocked(getAgentJobImage).mockResolvedValue(new Blob(['png'], { type: 'image/png' }));
    renderDocument('![Flow](images/flow.png)\n\n![Map](images/map.png)');
    expect(getAgentJobImage).not.toHaveBeenCalled();

    bringNear(screen.getByText('Image: Map'));

    expect(await screen.findByRole('img', { name: 'Map' })).toBeInTheDocument();
    expect(vi.mocked(getAgentJobImage).mock.calls.map(([, path]) => path)).toEqual([
      'docs/images/map.png',
    ]);
    expect(screen.getByText('Image: Flow')).toBeInTheDocument();
  });

  it('offers to open a repository image that cannot be shown', async () => {
    vi.mocked(getAgentJobImage).mockRejectedValue(new Error('image_too_large'));
    renderDocument('![Flow](images/flow.png)');

    fireEvent.click(await screen.findByRole('button', { name: 'Image: Flow' }));

    expect(openFile).toHaveBeenCalledWith('docs/images/flow.png');
  });

  it('drops HTML comments, breaks lines at <br> and leaves any other HTML as text', () => {
    const { container } = renderDocument(
      [
        '<!-- a note for editors -->',
        '',
        'First<br>second',
        '',
        '<script>alert(1)</script>',
        '',
        'Press <kbd>Enter</kbd>.',
      ].join('\n'),
    );

    expect(container).not.toHaveTextContent('a note for editors');
    expect(container.querySelector('br')).not.toBeNull();
    expect(container).toHaveTextContent('Firstsecond');
    expect(container.querySelector('script, kbd')).toBeNull();
    expect(container).toHaveTextContent('<script>alert(1)</script>');
    expect(container).toHaveTextContent('Press <kbd>Enter</kbd>.');
  });
});
