// @vitest-environment jsdom
// This app is mounted under the gateway's own hostname, and the gateway keeps its access token in
// `sessionStorage`, so a script that runs here could read it. The boundary is therefore this: model
// output and terminal contents never become script. That rests on react-markdown's defaults (it
// escapes raw HTML and strips dangerous URL schemes), so it is pinned here: adding `rehype-raw`
// must fail these tests.
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { Markdown, WorkspaceLinkProvider } from '@/components/ui/Markdown';

afterEach(cleanup);

describe('untrusted model output cannot become script', () => {
  it('escapes raw HTML rather than rendering it, a script tag included', () => {
    const { container } = render(<Markdown text={'<img src=x onerror="alert(1)">'} />);

    expect(container.querySelectorAll('img')).toHaveLength(0);
    expect(container.textContent).toContain('<img src=x');

    const script = render(<Markdown text={'<script>alert(1)</script>'} />);

    expect(script.container.querySelectorAll('script')).toHaveLength(0);
  });

  it.each([
    ['javascript:alert(1)', 'javascript'],
    ['JaVaScRiPt:alert(1)', 'mixed-case javascript'],
    ['data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==', 'data: html'],
    ['vbscript:msgbox(1)', 'vbscript'],
  ])('neutralises %s (%s) in a link', (url) => {
    const { container } = render(<Markdown text={`[click](${url})`} />);

    const href = container.querySelector('a')?.getAttribute('href') ?? '';
    expect(href.toLowerCase()).not.toMatch(/^(javascript|data|vbscript):/);
  });

  it('still renders an ordinary link, so the check above is not vacuous', () => {
    const { container } = render(<Markdown text={'[docs](https://example.org/x)'} />);

    expect(container.querySelector('a')?.getAttribute('href')).toBe('https://example.org/x');
  });
});

// An image in model output or repository content is fetched by the reader's
// browser the moment the conversation opens, which tells whoever chose the URL
// when and from where it was read. So no Markdown image is ever an `<img>`: it
// is a link the reader may choose to follow.
describe('untrusted images are not fetched', () => {
  it('renders a remote image as a link to it, never as an image', () => {
    const { container } = render(
      <Markdown text={'Done. ![build status](https://tracker.example/p.gif?u=42)'} />,
    );

    expect(container.querySelectorAll('img')).toHaveLength(0);
    const link = screen.getByRole('link', { name: 'Image: build status' });
    expect(link).toHaveAttribute('href', 'https://tracker.example/p.gif?u=42');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.getAttribute('rel')).toContain('noreferrer');
  });

  it('does not request a same-origin path either', () => {
    const { container } = render(<Markdown text={'![](/agents/api/v1/session/logout)'} />);

    expect(container.querySelectorAll('img')).toHaveLength(0);
    expect(screen.getByRole('link', { name: 'Image' })).toHaveAttribute(
      'href',
      '/agents/api/v1/session/logout',
    );
  });

  it('keeps a linked image a single link', () => {
    const { container } = render(
      <Markdown text={'[![CI](https://ci.example/badge.svg)](https://ci.example/run/1)'} />,
    );

    expect(container.querySelectorAll('img')).toHaveLength(0);
    expect(container.querySelectorAll('a')).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Image: CI' })).toHaveAttribute(
      'href',
      'https://ci.example/run/1',
    );
  });

  it('offers nothing to follow for a source with a dangerous scheme', () => {
    const { container } = render(<Markdown text={'![x](javascript:alert(1))'} />);

    expect(container.querySelectorAll('img')).toHaveLength(0);
    expect(container.querySelectorAll('a')).toHaveLength(0);
    expect(container.textContent).toContain('Image: x');
  });

  it('opens an image that names a workspace file in the workspace pane', () => {
    const openFile = vi.fn();
    const { container } = render(
      <WorkspaceLinkProvider onOpenFile={openFile}>
        <Markdown text={'![chart](out/chart.png)'} />
      </WorkspaceLinkProvider>,
    );

    expect(container.querySelectorAll('img')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Image: chart' }));
    expect(openFile).toHaveBeenCalledWith('out/chart.png');
  });
});
