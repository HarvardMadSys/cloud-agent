import { describe, expect, it } from 'vitest';
import { read, sources } from '@/styles/colorTestSupport';

/**
 * Fails when a popup closes itself, a list answers the arrow keys, or a field tells an input
 * method's keys apart by hand, where a shared part does it.
 */

const AGENTS = 'components/features/agents';

const RULES: { name: string; use: string; pattern: RegExp; allowed: Record<string, string> }[] = [
  {
    name: 'closing on a press outside',
    use: 'components/ui/useDismissOutside',
    pattern: /addEventListener\(\s*['"`](?:pointerdown|mousedown)['"`]/,
    allowed: {
      'components/ui/useDismissOutside.ts': 'the hook',
      // These listen to presses for something other than closing a popup.
      'components/ui/Tooltip.tsx': 'a press anywhere hides a tooltip a touch opened',
      'lib/scroll.ts': 'a reader holding the scrollbar',
      'lib/heldPress.ts': 'a press on something that then moved',
      [`${AGENTS}/composer/nimbo/sources/promptText.ts`]: 'a press on Run with nothing to run',
      [`${AGENTS}/composer/nimbo/sources/tricksKept.ts`]: 'whether Nimbo is in the hand',
      [`${AGENTS}/composer/roomUnderBox.ts`]: 'keeps the page still under a press',
      [`${AGENTS}/job-detail/TaskOpeningView.tsx`]: 'keeps focus out of a view that is leaving',
      [`${AGENTS}/job-detail/composerRest.ts`]: 'whether focus came from a press',
      [`${AGENTS}/sidebar/useRowGuard.ts`]: 'where the pointer is over the list',
    },
  },
  {
    name: 'an arrow key',
    use: 'components/ui/listKeys, or choiceItems for tabs',
    pattern: /['"` ]Arrow(?:Up|Down|Left|Right)\b/,
    allowed: {
      'components/ui/listKeys.ts': 'the keys',
      // What opens a list, or leads into and out of one.
      'components/ui/usePopupMenu.ts': 'opens the menu from its button',
      'components/ui/Select.tsx': 'Alt+ArrowUp closes the list',
      'components/ui/selectModel.ts': 'opens the list from its button',
      'components/ui/SuggestionInput.tsx': 'opens the list from its field',
      [`${AGENTS}/composer/Picker.tsx`]: 'opens the list from its button',
      [`${AGENTS}/composer/RunSettings.tsx`]: 'opens the panel from its button',
      [`${AGENTS}/sidebar/AccountMenu.tsx`]: 'into a submenu and out of it',
      [`${AGENTS}/sidebar/AgentsSidebar.tsx`]: 'from the search field to its results',
      [`${AGENTS}/goal/useGoalCommand.ts`]: 'leaves Home and End to the message box',
      // The home page is downloaded whole by a reader who signs out, so it brings no part of the
      // app with it (`first-load.spec.ts`).
      'components/features/landing/ProductWindowWorkspace.tsx': 'the tabs of a picture of the app',
      'components/ui/ListField.tsx': 'from its input to its entries, and Alt moves an entry',
      // Not lists: a value, a width, an order or a scroll position.
      'components/ui/AmountField.tsx': 'the next number up or down',
      'app/(agents)/admin/hosts/CapacityChart.tsx': 'a point on a chart',
      [`${AGENTS}/context/dashboard/ContextTrend.tsx`]: 'a point on a chart',
      'components/ui/TableScrollbar.tsx': 'a scrollbar',
      [`${AGENTS}/useResizablePane.ts`]: 'the width of a pane',
      [`${AGENTS}/sidebar/useSidebarReorder.ts`]: 'Alt and an arrow move a row',
      'lib/scroll.ts': 'the keys that scroll',
    },
  },
  {
    name: 'a key of an input method',
    use: 'isComposingText in lib/keyboardShortcuts',
    pattern: /\.isComposing\b|\bkeyCode\b/,
    allowed: {
      'lib/keyboardShortcuts.ts': 'the check',
      'components/ui/SearchField.tsx': 'whether the text typed is finished, not a key',
    },
  },
  {
    name: 'files dropped on the page',
    use: `${AGENTS}/attachments/useFileDrop`,
    pattern: /types\.includes\(['"`]Files['"`]\)/,
    allowed: { [`${AGENTS}/attachments/useFileDrop.ts`]: 'the hook' },
  },
];

/** A file without its comments, which may name what they describe. */
const code = (file: string) =>
  read(file)
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '');

const files = sources(/\.tsx?$/);

describe('popups and lists', () => {
  it.each(RULES)('$name comes from $use', ({ pattern, allowed }) => {
    const found = files.filter((file) => pattern.test(code(file)));
    expect(found.filter((file) => !(file in allowed))).toEqual([]);
    // An exception that no longer needs to be one is taken off the list.
    expect(Object.keys(allowed).filter((file) => !found.includes(file))).toEqual([]);
  });
});
