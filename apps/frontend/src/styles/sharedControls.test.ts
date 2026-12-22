import { describe, expect, it } from 'vitest';
import { read, sources } from './colorTestSupport';

/**
 * Fails when a small control is built by hand where `components/ui` has it: a switch, a spinner, a
 * disclosure or its chevron, or the tint of a tick box.
 */

const TRANSCRIPT = 'components/features/agents/conversation';

const RULES: { name: string; use: string; pattern: RegExp; allowed: Record<string, string> }[] = [
  {
    name: 'a switch',
    use: 'components/ui/Switch',
    pattern: /role="switch"/,
    allowed: { 'components/ui/Switch.tsx': 'the switch' },
  },
  {
    name: 'a tint for a tick box or a radio button',
    use: 'the `accent-color` rule in globals.css',
    pattern: /[\s"'`:]accent-(?:accent|crimson|\[|(?:gray|blue|red|rose|white|black)\b)/,
    allowed: {},
  },
  {
    name: 'a turning ring',
    use: 'components/ui/Spinner',
    pattern: /\banimate-spin\b/,
    allowed: {
      'components/ui/Spinner.tsx': 'the spinner',
      'components/providers/ToastProvider.tsx': 'one of a toast’s three marks',
      [`${TRANSCRIPT}/StatusRows.tsx`]: 'one of a run’s step marks',
      [`${TRANSCRIPT}/activityIcons.tsx`]: 'one of a tool call’s outcome marks',
    },
  },
  {
    name: 'a <details>',
    use: 'components/ui/Disclosure',
    pattern: /<details\b(?!>`)/,
    allowed: {
      // The transcript holds the reader's place itself as these open (`heldDisclosure.ts`).
      [`${TRANSCRIPT}/ChatMessages.tsx`]: 'transcript',
      [`${TRANSCRIPT}/ReasoningMessage.tsx`]: 'transcript',
      [`${TRANSCRIPT}/SubagentPane.tsx`]: 'transcript',
      [`${TRANSCRIPT}/ThreadTurn.tsx`]: 'transcript',
      [`${TRANSCRIPT}/ToolActivityDetails.tsx`]: 'transcript',
      [`${TRANSCRIPT}/ToolRun.tsx`]: 'transcript',
      'components/features/agents/job-detail/JobTranscript.tsx': 'transcript',
      // The turn footer's table, which the transcript draws.
      'components/features/agents/measurements/ToolTimingTable.tsx': 'transcript',
    },
  },
  {
    name: 'a chevron that turns',
    use: 'components/ui/DisclosureChevron or PopupChevron',
    pattern: /\? '-?rotate-(?:90|180)'|: '-?rotate-(?:90|180)'|group-open(?:\/\w+)?:-?rotate-/,
    allowed: {
      'components/ui/DisclosureChevron.tsx': 'the chevron',
      'components/ui/PopupChevron.tsx': 'the chevron',
    },
  },
];

/** A file without its comments, which may name what they describe. */
const code = (file: string) =>
  read(file)
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '');

const files = sources(/\.tsx$/);

describe('shared controls', () => {
  it.each(RULES)('$name comes from $use', ({ pattern, allowed }) => {
    const found = files.filter((file) => pattern.test(code(file)));
    expect(found.filter((file) => !(file in allowed))).toEqual([]);
    // An exception that no longer needs to be one is taken off the list.
    expect(Object.keys(allowed).filter((file) => !found.includes(file))).toEqual([]);
  });
});
