import { describe, expect, it } from 'vitest';
import { read, sources } from './colorTestSupport';

/**
 * Everything that scrolls on its own is `ScrollArea`, or has its classes, so that it stretches,
 * springs back and keeps its scroll to itself in the same way.
 */

/** Scrolls up and down. */
const SCROLLS = /\boverflow-(?:y-)?(?:auto|scroll)\b/;
/** A box of limited height inside a page. `max-h-full` and `max-h-none` are no limit. */
const LIMITED = /\bmax-h-(?!full\b|none\b)/;
const UNLIMITED = /\bmax-h-(?:full|none)\b/;
const COMMENT = /^\s*(?:\/\/|\/?\*|\{\/\*)/;

const byHand = (line: string) =>
  SCROLLS.test(line) && !COMMENT.test(line) && (!LIMITED.test(line) || UNLIMITED.test(line));

const ALLOWED: Record<string, string> = {
  'app/(agents)/OpeningShell.tsx': 'the outline of the page',
  'app/(agents)/layout.tsx': 'the page, with nothing behind it to scroll',
  'components/ui/ScrollArea.tsx': 'the part',
  'components/features/agents/composer/PendingMessageQueue.tsx': 'a box whose height is a fold',
  'components/features/agents/conversation/ToolCallReadingView.tsx': 'a box in the transcript',
  'components/features/agents/skills/SkillSelectionFrame.tsx': 'a box in a dialog that scrolls',
  'components/features/agents/trajectory/StepDetailParts.tsx': 'boxes in a panel that scrolls',
  'components/features/agents/trajectory/TrajectoryOverviewCard.tsx': 'a card over the step list',
  'components/features/agents/workspace/ChangedFilePreview.tsx': 'a box in the Changes list',
  'components/features/agents/workspace/TerminalWorkspace.tsx': 'the terminals, in a pane',
};

/** Admin's pages wrap themselves in one, though the shell scrolls them. */
const ADMIN_PAGE = /^app\/\(agents\)\/admin\/.*(?:page|not-found)\.tsx$/;

const lines = (name: string) => read(name).split('\n');

describe('what scrolls on its own', () => {
  it('has the shared classes', () => {
    const found = sources()
      .filter((name) => !ADMIN_PAGE.test(name))
      .filter((name) => lines(name).some(byHand));
    expect(found.sort()).toEqual(Object.keys(ALLOWED).sort());
  });

  it.each([
    ['<div className="min-h-0 flex-1 overflow-y-auto">', true],
    ['<div className="max-h-full overflow-y-auto">', true],
    ['<div className="max-h-80 overflow-auto lg:max-h-none">', true],
    ['<div className="max-h-80 overflow-y-auto">', false],
    ['<div className="overflow-y-auto max-h-[12rem]">', false],
    ['<div className="overflow-x-auto">', false],
    [' * `overflow-y-auto` in a comment', false],
  ])('knows one by its line: %s', (line, expected) => {
    expect(byHand(line)).toBe(expected);
  });

  it('is never kept from stretching past its ends', () => {
    const found = sources().filter((name) => /\boverscroll-(?:y-)?none\b/.test(read(name)));
    // It names the class to say why not to use it.
    expect(found).toEqual(['components/ui/ScrollArea.tsx']);
  });
});
