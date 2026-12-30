import { describe, expect, it } from 'vitest';
import { read, sources } from './colorTestSupport';

/**
 * Fails when a small control is built by hand where `components/ui` has it: a switch, a spinner, a
 * disclosure or its chevron, the tint of a tick box, an icon button, a copy to the clipboard or a
 * box of code.
 */

const TRANSCRIPT = 'components/features/agents/conversation';

/** `allowed` names files, or a folder by its `/`. */
const RULES: { name: string; use: string; pattern: RegExp; allowed: Record<string, string> }[] = [
  {
    name: 'a switch',
    use: 'components/ui/Switch',
    pattern: /(?<!\[)role="switch"/,
    allowed: { 'components/ui/Switch.tsx': 'the switch' },
  },
  {
    name: 'a tint for a tick box or a radio button',
    use: 'the `accent-color` rule in elements.css',
    pattern: /[\s"'`:]accent-(?:accent|crimson|\[|(?:gray|blue|red|rose|white|black)\b)/,
    allowed: {},
  },
  {
    name: 'a turning ring',
    use: 'components/ui/Spinner',
    pattern: /\banimate-spin\b/,
    allowed: {
      'components/ui/Spinner.tsx': 'the spinner',
      'components/ui/StatusGlyph.tsx': 'one of a task’s five marks',
      'components/providers/ToastProvider.tsx': 'one of a toast’s three marks',
      [`${TRANSCRIPT}/StatusRows.tsx`]: 'one of a run’s step marks',
    },
  },
  {
    name: 'a dot that pulses',
    use: 'components/ui/LiveDot',
    pattern: /(?<![\w-])ui-pulse\b/,
    allowed: {
      'components/ui/LiveDot.tsx': 'the dot',
      'components/features/agents/job-detail/ComposerStatusLine.tsx': 'the ring of a new to-do',
      'components/features/agents/job-detail/RunStatusPill.tsx': 'in the colour of the run’s state',
      'components/features/agents/sidebar/SidebarRows.tsx':
        'the words of a row that is being saved',
    },
  },
  {
    name: 'a <details>',
    use: 'components/ui/Disclosure',
    pattern: /<details\b(?!>`)/,
    allowed: {
      // The transcript holds the reader's place itself as these open (`heldDisclosure.ts`).
      [`${TRANSCRIPT}/ChatMessages.tsx`]: 'transcript',
      [`${TRANSCRIPT}/SubagentPane.tsx`]: 'transcript',
      [`${TRANSCRIPT}/ToolActivityDetails.tsx`]: 'transcript',
      [`${TRANSCRIPT}/steps/ReasoningLine.tsx`]: 'transcript',
      'components/features/agents/goal/GoalRoundNote.tsx': 'transcript',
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
  {
    // One that has the base or a look written out, or the class of one that waits. What has none of
    // these is not seen, such as a tab, a row of a menu (`menuStyles.ts`) or a button that dims
    // itself with `disabled:opacity-50`.
    name: 'a button of words',
    use: 'components/ui/Button, or its buttonClass',
    pattern:
      /\bui-button(?:(?![\w*-])|-(?:\$|(?:primary|secondary|ghost|danger|quiet|compact|held)(?![\w-])))/,
    allowed: {
      // Not converted yet.
      'app/(agents)/admin/': 'its pages',
      'components/features/admin/': 'its pages',
      'components/features/agents/context/commands/CommandRow.tsx': 'the ways to its step and run',
      'components/features/agents/context/dashboard/SelectedRequest.tsx':
        'the ways to its step and run',
      'components/features/agents/trajectory/TrajectoryToolbar.tsx':
        'Download log, and the range that it clears',
      // The shared parts themselves.
      'components/ui/Button.tsx': 'the button',
      'components/ui/IconButton.tsx': 'an icon alone',
      'components/ui/menuStyles.ts': 'the rows of a menu',
      'components/ui/RetryNotice.tsx': 'its button, or a word in the ink of the message',
      'components/ui/SegmentedControl.tsx': 'the choices while one is saved',
      'components/ui/SheetList.tsx': 'the rows of a sheet',
      'components/ui/ShowMore.tsx': 'its four looks',
      'components/ui/Switch.tsx': 'the switch',
      // A look that `Button` does not have.
      'components/features/agents/composer/ContextBar.tsx': 'takes away a chip, inside it',
      'components/features/agents/composer/ConversationComposer.tsx':
        'Send, filled around its icon',
      'components/features/agents/composer/PendingMessageQueue.tsx': 'the small actions in a line',
      'components/features/agents/composer/PhoneMessageActions.tsx': 'round, under a thumb',
      'components/features/agents/composer/PromptRewrite.tsx': 'three faces in one place',
      'components/features/agents/composer/RepositoryPanel.tsx': 'in the foot of a menu',
      [`${TRANSCRIPT}/SideChatComposer.tsx`]: 'Stop, outlined around its icon',
      'components/features/agents/job-detail/GitPanel.tsx': 'a small word at the end of a heading',
      'components/features/agents/mcp/McpSessionPanel.tsx': 'words that look like the links beside',
      'components/features/agents/sidebar/ArchiveMessages.tsx': 'a word in a notice',
      'components/features/settings/ModelSuggestions.tsx': 'underlined, under a field',
      // The look is from `buttonClass`; how it waits is its own.
      'components/features/agents/composer/GettingStartedSteps.tsx': 'classes for StepAction',
      'components/features/settings/GettingStartedSettings.tsx': 'classes for StepAction',
      'components/features/agents/fork/ForkActionButton.tsx': 'is pressed no more, and says why',
      'components/features/settings/ProfileSettings.tsx': 'Save, disabled only without the focus',
      // No button.
      'components/features/agents/composer/nimbo/sources/promptText.ts': 'finds Run',
      'components/features/agents/skills/SkillDefault.tsx': 'a tick box',
    },
  },
  {
    // `:enabled` is also true of a held control, which is `aria-disabled` to keep the focus.
    name: 'the look of a control that can be used',
    use: 'the `ready:` variant (design/tokens/ready.ts)',
    pattern: /[\s"'`:]enabled:(?!not\()[a-z[!]/,
    allowed: {},
  },
  {
    name: 'the hover of a button that can be held',
    use: 'the `ready:` variant (design/tokens/ready.ts)',
    pattern:
      /["'`](?=[^"'`]*\bui-button-held\b)(?:[^"'`]*\s)?(?!\S*\b(?:ready|disabled):)(?:[^\s"'`]+:)?(?:hover|active):/,
    allowed: {},
  },
  {
    name: 'an icon button',
    use: 'components/ui/IconButton',
    pattern: /\bui-icon-button\b/,
    allowed: {
      'app/(agents)/admin/StepLink.tsx': 'a link to the one before or after',
      'components/ui/IconButton.tsx': 'the button',
      'components/ui/PageHeader.tsx': 'finds one among a page’s actions',
      'components/features/agents/composer/ConversationComposer.tsx': 'Send, filled',
      [`${TRANSCRIPT}/SideChatComposer.tsx`]: 'Stop, outlined',
    },
  },
  {
    // A square of its own size or padding around one icon. A class list kept in a constant is not
    // seen, nor is one with neither.
    name: 'an icon button without its class',
    use: 'components/ui/IconButton',
    pattern:
      /<[Bb]utton\b[^<]*?className=\{?["'`][^"'`]*(?:[\s"'`]h-(\d+) w-\1\b|[\s"'`]p-(?:0\.5|1|1\.5|2)[\s"'`])[^<]*<(?:[A-Z]\w*\b[^<]*\/>|svg\b[\s\S]*?<\/svg>)\s*<\/[Bb]utton>/,
    allowed: {
      'app/(agents)/admin/AccountAnchor.tsx': 'an account’s initial',
      'components/features/agents/attachments/AttachmentStrip.tsx': 'laid on a picture',
      'components/features/agents/composer/PhoneMessageActions.tsx':
        'the filled Send and Stop of a phone’s message box',
      'components/features/agents/job-detail/HeaderControls.tsx':
        'a 36px toggle of the task header',
      'components/features/agents/sidebar/ForkChevron.tsx': 'laid over the end of a row',
      'components/features/agents/sidebar/PhoneListFoot.tsx':
        'the round button in New task’s place, as large as that',
      'components/ui/InfoPopover.tsx': 'a round mark beside a heading',
      'components/ui/TableScroll.tsx': 'outlined, at the edge of a wide table',
    },
  },
  {
    name: 'a field with no height',
    use: '`ui-input`, or a height for a mouse and one for a touch',
    pattern:
      /<input\b(?![^<]*\btype=(?:"|\{[^}]*')(?:checkbox|radio|file|hidden))[^<]*?className="(?![^"]*(?:\bui-input\b|(?<=[\s"])(?:min-h|h|py|p)-))/,
    allowed: {},
  },
  {
    name: 'the head of a pane',
    use: 'components/ui/PaneHeader',
    pattern: /<header\b[^<>]*\sclassName=\{?["'`][^"'`]*\bflex\b[^"'`]*\bborder-b\b/,
    allowed: {
      [`${TRANSCRIPT}/SubagentPane.tsx`]: 'the head of one subagent among those it lists',
      'components/features/agents/workspace/TerminalPane.tsx': 'the tabs of the terminals',
    },
  },
  {
    name: 'a copy to the clipboard',
    use: 'components/ui/CopyButton, or useCopy for a button of its own',
    pattern: /\bclipboard\s*\??\.\s*write(?:Text)?\b/,
    allowed: {
      'components/ui/CopyFeedback.tsx': 'useCopy',
      'components/features/agents/trajectory/StepDetailParts.tsx': 'a shortcut, with no button',
    },
  },
  {
    name: 'a box of code',
    use: 'components/ui/CodeBox',
    pattern: /<pre\b/,
    allowed: {
      'components/ui/CodeBox.tsx': 'the box',
      'components/ui/Markdown.tsx': 'a fence in prose',
      'components/ui/BoundedMarkdown.tsx': 'prose too deep to format',
      [`${TRANSCRIPT}/ChatMessages.tsx`]: 'the dark log of a message',
      [`${TRANSCRIPT}/steps/StepEvidence.tsx`]: 'a text the transcript folds',
      [`${TRANSCRIPT}/ToolCallReadingView.tsx`]: 'a diff',
      'components/features/agents/job-detail/GitPanel.tsx': 'a diff',
      'components/features/agents/workspace/RecordedDiffPanel.tsx': 'a diff',
      'components/features/agents/workspace/WorkspaceNotebook.tsx': 'code beside its number',
    },
  },
  {
    name: 'a button that shows more or less of a list or a text',
    use: 'components/ui/ShowMore',
    pattern:
      /<[Bb]utton\b(?:(?!<\/[Bb]utton>)[\s\S])*?(?:(?:\b[Ss]how|\b[Ll]oad)\s?(?:[Mm]ore|[Ll]ess|[Aa]ll|[Ff]ull|[Ff]ewer|[Ee]arlier|[Oo]lder)|\b(?:more|fewer|earlier)'\)|\b(?:More|Less)\b)/,
    allowed: {
      'app/(agents)/admin/AdminNoticePlace.tsx': 'in the line of a tinted notice',
      'app/(agents)/admin/settings/SettingResults.tsx': 'ends the search, beside its heading',
      'components/features/agents/context/dashboard/PartsTable.tsx':
        'a row of the table, with the figures of what it folds',
      [`${TRANSCRIPT}/steps/StepGroup.tsx`]: 'a line of the transcript, with the icon of its steps',
      'components/features/usage/ContextActivityHeatmap.tsx': 'the pages of a calendar',
    },
  },
  {
    name: 'a word that tries again what failed',
    use: 'components/ui/RetryNotice with layout="inline"',
    pattern:
      /<[Bb]utton\b(?:(?!<\/[Bb]utton>)[\s\S])*?(?:look="link"|className=\{?["'`](?:[^"'`]*\s)?(?:underline|ui-link)\b)(?:(?!<\/[Bb]utton>)[\s\S])*?(?:[Rr]etry|[Rr]eload|[Rr]efresh)/,
    allowed: {
      'components/features/agents/NewVersionNotice.tsx': 'loads a new version: nothing has failed',
      'components/features/agents/fork/ForkParent.tsx': 'between the rules of a divider',
    },
  },
  {
    name: 'an empty list in a box',
    use: 'components/ui/EmptyState with `boxed`',
    // Dashed with its words in the middle, or a line in the quiet ink with a border all round.
    pattern:
      /["'`](?=[^"'`]*\bborder-dashed\b)(?=[^"'`]*\btext-center\b)|<(?:p|li)\b[^>]*className=\{?["'`](?=[^"'`]*(?<=[\s"'`])border\s)(?=[^"'`]*\btext-(?:secondary|muted)\b)/,
    allowed: {
      'components/features/agents/context/commands/CommandExecutions.tsx':
        'the line that stands there while the list is read',
      'components/features/agents/environment/WorkspaceEnvironment.tsx':
        'says that the environment is archived',
      'components/features/auth/TermsDocument.tsx':
        'a note over the terms, which are there to read',
      'components/ui/EmptyState.tsx': 'the part',
    },
  },
  {
    name: 'a filter that is removed',
    use: 'AppliedFilter in components/ui/FilterChip',
    pattern:
      /<(IconButton|[Bb]utton)\b(?:(?!<\/\1>)[\s\S])*?[Ff]ilter(?!\()(?:(?!<\/\1>)[\s\S])*?<CloseIcon/,
    allowed: {},
  },
  {
    name: 'the touch size a control already has',
    use: 'the coarse pointer rule in touch.css',
    // Written out only where the control is made smaller than its own 32px for a mouse.
    pattern:
      /["'`](?=[^"'`]*\bui-(?:button|icon-button|tab|input)\b)(?=[^"'`]*pointer:coarse\)\]:min-h-11)(?![^"'`]*\smin-h-\d)[^"'`]*["'`]/,
    allowed: {
      'components/features/agents/models/OfferedModels.tsx': 'one of its two sizes is smaller',
    },
  },
  {
    name: 'a height that a touch cannot enlarge',
    use: 'the 32px of the control itself',
    pattern: /["'`][^"'`]*\bui-(?:button|icon-button|tab|input)\b[^"'`]*\smin-h-8\b/,
    allowed: {},
  },
];

/** A file without its comments, which may name what they describe. */
const code = (file: string) =>
  inFull(
    read(file)
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, ''),
  );

/**
 * The code with its class lists written out: the constants of the same file, and `ui-button*` where
 * `Button` or `buttonClass` adds `ui-button`, which a link in a text does not have.
 */
function inFull(text: string) {
  let full = text;
  const constants = [...text.matchAll(/\bconst (\w+) =\s*["'`]([^"'`]*)["'`];/g)];
  // The last first, since one may be made of those before it.
  for (const [, name, list] of constants.reverse()) {
    full = full
      .replaceAll(`className={${name}}`, `className="${list}"`)
      .replaceAll(`\${${name}}`, list);
  }
  return full
    .replace(/\$\{buttonClass\([^)]*\)\}/g, 'ui-button*')
    .replace(
      /<Button\b(?!(?:(?!<\/?[A-Za-z])[\s\S])*?look="link")(?:(?!<\/?[A-Za-z])[\s\S])*?className=\{?["'`]/g,
      '$&ui-button* ',
    );
}

const files = sources();

describe('shared controls', () => {
  it.each(RULES)('$name comes from $use', ({ pattern, allowed }) => {
    const found = files.filter((file) => pattern.test(code(file)));
    const places = Object.keys(allowed);
    expect(found.filter((file) => !places.some((place) => file.startsWith(place)))).toEqual([]);
    // An exception that no longer needs to be one is taken off the list.
    expect(places.filter((place) => !found.some((file) => file.startsWith(place)))).toEqual([]);
  });
});
