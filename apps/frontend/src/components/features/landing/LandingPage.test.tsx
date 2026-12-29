// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { getAuthOptions, type AuthOptions } from '@/lib/api/accounts';
import { loadDictionary, translate } from '@/lib/i18n/translate';
import { LandingPage } from './LandingPage';
import {
  EXAMPLES,
  STAGES,
  stageBeats,
  stageDuration,
  type DemoFrame,
  type DemoStage,
} from './demoScript';
import { FIRST_PLAY_MS, HOLD_MS, SETTLE_MS } from './useDemoPlayer';
import { held } from '@/test/heldRequest';
import { authOptions } from '@/test/accounts';

// Chinese loads on demand, and these tests read it synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

vi.mock('@/lib/api/accounts', async (original) => ({
  ...(await original<typeof import('@/lib/api/accounts')>()),
  getAuthOptions: vi.fn(),
}));

function options(changes: Partial<AuthOptions> = {}): AuthOptions {
  return authOptions(changes);
}

const demo = () => screen.getByRole('group', { name: /Cloud Agent/ });
const row = () => demo().querySelector('[data-demo="pr-row"]');
const message = () => demo().querySelector('[data-demo="message"]');
const composer = () => demo().querySelector('[data-demo="composer"]');
const suggestion = () => demo().querySelector('[data-demo="suggestion"]');
const rewrite = () => demo().querySelector('[data-demo="rewrite"]');
/** Which example is on screen, by the prompt its thread holds. */
const playing = () => EXAMPLES.findIndex((example) => message()?.textContent === example.prompt);
const nimbo = () => demo().querySelector('[data-demo="nimbo"]');
const ask = () => demo().querySelector('[data-demo="ask"]');
const pullRequest = () => demo().querySelector<HTMLElement>('[data-demo="pr"]');
/** The app's own mark of reasoning, where its pages turn. */
const thinking = () => [
  ...demo().querySelectorAll<HTMLElement>('[data-reasoning-mark="thinking"]'),
];
const CHOSEN_STARTS = 700;
/** When the first example has played to its end and been held, and the second is next. */
const SECOND_CHOSEN =
  SETTLE_MS +
  FIRST_PLAY_MS +
  STAGES.reduce<number>((sum, stage) => sum + stageDuration(EXAMPLES[0], stage), 0) +
  HOLD_MS;

function beatTimeIn(stage: DemoStage, matches: (patch: Partial<DemoFrame>) => boolean): number {
  let time = 0;
  for (const beat of stageBeats(EXAMPLES[0], stage)) {
    time += beat.wait;
    if (matches(beat.patch)) return time;
  }
  throw new Error('no such beat');
}

function beatTime(index: number, matches: (patch: Partial<DemoFrame>) => boolean): number {
  let time = 0;
  for (const beat of stageBeats(EXAMPLES[index], 0)) {
    time += beat.wait;
    if (matches(beat.patch)) return time;
  }
  throw new Error('no such beat');
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  vi.mocked(getAuthOptions).mockReset().mockResolvedValue(options());
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the signed-out home page', () => {
  it('says what the product is and offers sign-up while the deployment takes sign-ups', async () => {
    render(<LandingPage />);
    await advance(0);

    const hero = screen.getByRole('region', { name: /Free coding agents/ });
    expect(hero.querySelector('h1')?.previousElementSibling).toBeNull();
    expect(hero).toHaveTextContent('No setup, and no machine to keep running.');
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
      'Free sandboxes.Free LLM inference.',
      'Learn to get morefrom your agents.',
      'Eight agents.One workspace.',
      'Work from anywhere.It’s all in the cloud.',
      'One memory,shared across agents.',
      'What’s next on your list?',
      'With thanks for the support of',
    ]);
    const course = within(screen.getByRole('region', { name: /Learn to get more/ })).getByRole(
      'link',
      { name: 'Harvard CS2680' },
    );
    expect(course).toHaveAttribute('href', 'https://cs2680.com');
    expect(course).toHaveAttribute('target', '_blank');
    expect(within(hero).getByRole('link', { name: 'Sign up' })).toHaveAccessibleDescription(
      'An admin reviews access after sign-up.',
    );
    const nav = screen.getByRole('navigation', { name: 'Account' });
    expect(within(nav).getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
    expect(within(nav).getByRole('link', { name: 'Sign up' })).toHaveAttribute('href', '/signup');
    const agents = screen.getByRole('list', { name: 'Supported agents' });
    for (const name of [
      'Claude Code',
      'Codex',
      'pi',
      'OpenCode',
      'Kilo Code',
      'Grok Build',
      'Muse Code',
      'Antigravity',
    ])
      expect(within(agents).getByText(name)).toBeInTheDocument();
    // The page is the same on every deployment, so free inference says where it holds.
    expect(screen.getByRole('region', { name: /Free sandboxes/ })).toHaveTextContent(
      'the models included here',
    );
    // Only the agents that are given a task's memories are named with the shared memory.
    const memory = screen.getByRole('region', { name: /One memory/ });
    expect(memory).toHaveTextContent('Always run the tests before you commit.');
    for (const name of ['Codex', 'pi', 'OpenCode', 'Kilo Code'])
      expect(within(memory).getByText(name)).toBeInTheDocument();
    expect(memory).not.toHaveTextContent('Grok Build');
    // The improved request is the one that the demo sends.
    expect(screen.getByRole('region', { name: /Learn to get more/ })).toHaveTextContent(
      EXAMPLES[1].prompt.replaceAll('\n', ' '),
    );
  });

  it('credits Harvard SEAS and MaDSys beside the product name, each linked in a new tab', async () => {
    render(<LandingPage />);
    await advance(0);

    const header = screen.getByRole('banner');
    expect(header).toHaveTextContent('Built at Harvard SEAS · MaDSys');
    const credits = {
      'Harvard SEAS': 'https://seas.harvard.edu/',
      MaDSys: 'https://madsys.seas.harvard.edu/',
    };
    for (const [name, href] of Object.entries(credits)) {
      const link = within(header).getByRole('link', { name });
      expect(link).toHaveAttribute('href', href);
      expect(link).toHaveAttribute('target', '_blank');
    }
  });

  it('thanks the organizations that support the project by logo, each linked in a new tab', async () => {
    render(<LandingPage />);
    await advance(0);

    const thanks = screen.getByRole('region', { name: 'With thanks for the support of' });
    const supporters = {
      'Harvard SEAS': 'https://seas.harvard.edu/',
      NVIDIA: 'https://www.nvidia.com/',
      Google: 'https://about.google/',
      Lambda: 'https://lambda.ai/',
    };
    const links = within(thanks).getAllByRole('link');
    expect(links.map((link) => link.textContent)).toEqual(Object.keys(supporters));
    for (const [name, href] of Object.entries(supporters)) {
      const link = within(thanks).getByRole('link', { name });
      expect(link).toHaveAttribute('href', href);
      expect(link).toHaveAttribute('target', '_blank');
      expect(link.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
    }
  });

  it('rewrites the draft into a full prompt with the success check, which is what is sent', async () => {
    render(<LandingPage />);
    await advance(SECOND_CHOSEN);
    const second = EXAMPLES[1];
    const pressed = beatTime(1, (patch) => patch.rewrite === 'pressed');
    const done = beatTime(1, (patch) => patch.rewrite === 'done');

    await advance(CHOSEN_STARTS + pressed - 150);
    expect(composer()).toHaveTextContent(second.draft ?? '');
    expect(composer()).not.toHaveTextContent('Success criteria');
    expect(suggestion()).toHaveAttribute('data-lit', 'true');
    expect(suggestion()).toHaveTextContent(
      '4 recent change requests did not include clear success checks.',
    );
    expect(rewrite()).toHaveAttribute('data-state', 'idle');
    // No list is open over the suggestion yet.
    expect(suggestion()?.parentElement).toHaveAttribute('data-covered', 'false');

    // Improve prompt is among the prompt options, which open under the box.
    await advance(150 + 170 + 100);
    expect(rewrite()).toHaveAttribute('data-state', 'busy');
    expect(rewrite()).toHaveTextContent('Improving…');
    expect(rewrite()).toHaveTextContent('Ask clarification questions first');
    expect(rewrite()?.parentElement).toHaveAttribute('data-show', 'true');
    expect(suggestion()?.parentElement).toHaveAttribute('data-covered', 'true');

    await advance(done - pressed - 170);
    expect(rewrite()).toHaveAttribute('data-state', 'done');
    expect(rewrite()).toHaveTextContent('Prompt improved.');
    expect(composer()).toHaveTextContent('Objective: pull the duplicated retry logic');
    expect(composer()).toHaveTextContent(
      'Success criteria: tests show when it recovers and when it gives up.',
    );
    // Nothing is sent until the rewrite has been read. The suggestion it
    // follows is still lit, under the open prompt options.
    expect(message()).toHaveAttribute('data-in', 'false');
    expect(suggestion()).toHaveAttribute('data-lit', 'true');
    expect(suggestion()?.parentElement).toHaveAttribute('data-covered', 'true');

    await advance(stageDuration(second, 0) - done + 300);
    expect(message()).toHaveAttribute('data-in', 'true');
    expect(message()).toHaveTextContent(second.prompt, { normalizeWhitespace: false });
    expect(message()?.querySelector('b')).toHaveTextContent('Objective:');
    expect(message()).not.toHaveTextContent(second.draft ?? '');
    expect(rewrite()).toHaveAttribute('data-state', 'idle');
  });

  it('has Nimbo read the prompt, like the better one, cheer as it is sent and go with the page', async () => {
    render(<LandingPage />);
    await advance(SECOND_CHOSEN);
    const typed = beatTime(1, (patch) => patch.typed !== undefined);
    const done = beatTime(1, (patch) => patch.rewrite === 'done');

    await advance(CHOSEN_STARTS);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
    expect(nimbo()).toHaveAttribute('data-reads', 'false');
    await advance(typed + 20);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
    expect(nimbo()).toHaveAttribute('data-reads', 'true');
    await advance(done - typed);
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    await advance(stageDuration(EXAMPLES[1], 0) - done);
    expect(nimbo()).toHaveAttribute('data-mood', 'cheering');
    expect(nimbo()).toHaveAttribute('data-out', 'false');
    await advance(300);
    expect(nimbo()).toHaveAttribute('data-out', 'true');
  });

  it('offers only sign-in when sign-up is closed', async () => {
    vi.mocked(getAuthOptions).mockResolvedValue(options({ signup_enabled: false }));
    render(<LandingPage />);
    await advance(0);

    expect(screen.queryByRole('link', { name: 'Sign up' })).not.toBeInTheDocument();
    expect(screen.queryByText(/reviews access after sign-up/)).not.toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Sign in' }).length).toBeGreaterThan(0);
  });

  it('stays usable when the account options cannot be read', async () => {
    vi.mocked(getAuthOptions).mockRejectedValue(new Error('offline'));
    render(<LandingPage />);
    await advance(0);

    expect(screen.queryByRole('link', { name: 'Sign up' })).not.toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Sign in' })[0]).toHaveAttribute('href', '/login');
  });

  it('reads in Chinese for a visitor who chose it', async () => {
    localStorage.setItem('agents.locale', 'zh-CN');
    render(
      <LocaleProvider>
        <LandingPage />
      </LocaleProvider>,
    );
    await advance(0);

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      '免费编程 Agent，点一下就开工。',
    );
    expect(screen.getAllByRole('link', { name: '注册' })[0]).toHaveAttribute('href', '/signup');
    expect(message()).toHaveTextContent(
      '给 CSV 导出补上测试，包括空文件的情况。以后每次提交前都先跑 make check。',
    );
    expect(within(demo()).getByText('根据你最近的请求给出的建议')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /一份记忆/ })).toHaveTextContent('Kilo Code');
    expect(screen.getByRole('region', { name: /学会用好/ })).toHaveTextContent('哈佛 CS2680');
    expect(screen.getByRole('region', { name: /八个 Agent/ })).toContainElement(
      screen.getByRole('list', { name: '支持的 Agent' }),
    );
    expect(screen.getByRole('region', { name: /沙箱免费/ })).toHaveTextContent('本站提供的模型');
    expect(screen.getByRole('region', { name: '感谢以下机构的支持' })).toHaveTextContent('NVIDIA');
  });

  it('gives its boxes the app’s own placeholders, which offer no @ mentions', async () => {
    // Nothing in the app completes files or sessions after an @, so the
    // drawing of its box must not promise it either.
    const sent = 1100 + stageDuration(EXAMPLES[0], 0) + 300;
    render(<LandingPage />);
    await advance(0);
    expect(composer()?.textContent).toBe(translate('en', 'composer.placeholder'));
    await advance(sent);
    expect(composer()?.textContent).toBe(translate('en', 'composer.followUpPlaceholder'));
    expect(composer()).not.toHaveTextContent('@');
    cleanup();

    localStorage.setItem('agents.locale', 'zh-CN');
    render(
      <LocaleProvider>
        <LandingPage />
      </LocaleProvider>,
    );
    await advance(0);
    expect(composer()?.textContent).toBe(translate('zh-CN', 'composer.placeholder'));
    await advance(sent);
    expect(composer()?.textContent).toBe(translate('zh-CN', 'composer.followUpPlaceholder'));
    expect(composer()).not.toHaveTextContent('@');
  });

  it('does not flash a Sign in hero CTA while account options are still loading', async () => {
    const resolveOptions = held<AuthOptions>();
    vi.mocked(getAuthOptions).mockReturnValue(resolveOptions.promise);
    render(<LandingPage />);

    // Only the header's Sign in link is present while options are in flight;
    // the hero and closing CTAs wait rather than flashing Sign in and flipping to Sign up.
    expect(screen.getAllByRole('link', { name: 'Sign in' })).toHaveLength(1);
    expect(screen.queryByRole('link', { name: 'Sign up' })).not.toBeInTheDocument();

    await resolveOptions.answer(options({ signup_enabled: true }));
    expect(screen.getAllByRole('link', { name: 'Sign up' }).length).toBeGreaterThanOrEqual(2);
  });

  it('plays a task from the new-task screen through saving its rule as a memory to an opened draft pull request, then moves to the next example', async () => {
    render(<LandingPage />);
    await advance(0);
    const first = EXAMPLES[0];
    const step = (text: string) => within(demo()).getByText(text).closest('li');

    expect(message()).toHaveAttribute('data-in', 'false');
    expect(within(demo()).getByText('What shall we build?')).toBeInTheDocument();
    expect(suggestion()).toHaveTextContent('Suggested from your recent requests');
    expect(suggestion()).toHaveTextContent('Make success explicit');
    // The first example states its rule; it is not the one that follows the suggestion.
    expect(suggestion()).toHaveAttribute('data-lit', 'false');
    expect(playing()).toBe(0);
    expect(step('memory · memory_save')).toHaveAttribute('data-started', 'false');

    await advance(1100 + stageDuration(first, 0) + 300);
    expect(message()).toHaveAttribute('data-in', 'true');
    expect(message()).toHaveTextContent(first.prompt);

    // While it works, the box queues and the header offers Stop.
    expect(within(demo()).getByText('Stop')).toBeInTheDocument();
    expect(within(demo()).getByText('Queue')).toBeInTheDocument();

    // Between two calls it thinks.
    await advance(400);
    expect(thinking()).toHaveLength(1);
    // As in the app, the steps have a ground of their own from the first call on.
    const ground = () => step('memory · memory_save')?.parentElement?.dataset.ground;
    expect(ground()).toBe('false');

    await advance(stageDuration(first, 1) - 400);
    expect(ground()).toBe('true');
    expect(thinking()).toHaveLength(0);
    expect(within(demo()).queryByText('Stop')).not.toBeInTheDocument();
    expect(within(demo()).queryByText('Queue')).not.toBeInTheDocument();
    expect(step('memory · memory_save')).toHaveAttribute('data-done', 'true');
    expect(step('memory · memory_save')).toHaveTextContent('saved');
    expect(step('Run make check before every commit')).toBe(step('memory · memory_save'));
    expect(step('Create csv.test.ts')).toHaveTextContent('+48');
    expect(step('Create csv.test.ts')).toHaveTextContent('2s');
    expect(step('Run npm test -- csv')).toHaveAttribute('data-failed', 'true');
    expect(step('Run npm test -- csv')).toHaveTextContent('1 failed');
    expect(step('Run make check')).toHaveAttribute('data-done', 'true');
    expect(step('Run make check')).toHaveTextContent('12 passed');
    expect(within(demo()).getByText('5 tool calls')).toBeInTheDocument();
    expect(within(demo()).getByText(/I saved your rule as a memory/)).toBeInTheDocument();

    // The run's footer offers its changes and what it ran. Then its owner asks for the pull
    // request in the same box, as in the app, which has no button for it.
    const reviewed = stageDuration(first, 2);
    const asking = beatTimeIn(2, (patch) => patch.row === 'shown');
    await advance(asking + 100);
    expect(row()).toHaveTextContent('View changes');
    expect(composer()).toHaveTextContent('Open a draft pull request.');
    expect(ask()).toHaveAttribute('data-in', 'false');

    const opening = beatTimeIn(2, (patch) => patch.row === 'busy');
    await advance(opening - asking);
    expect(row()).toHaveAttribute('data-state', 'busy');
    expect(thinking()).toHaveLength(1);
    expect(pullRequest()).toContainElement(thinking()[0]);

    await advance(reviewed - opening - 100);
    expect(row()).toHaveAttribute('data-state', 'opened');
    expect(thinking()).toHaveLength(0);
    expect(ask()).toHaveAttribute('data-in', 'true');
    expect(ask()).toHaveTextContent('Open a draft pull request.');
    // The changes are the last turn's to show.
    expect(row()).not.toHaveTextContent('View changes');
    expect(pullRequest()).toHaveTextContent('View changes');
    expect(composer()?.textContent).toBe(translate('en', 'composer.followUpPlaceholder'));
    expect(pullRequest()).toHaveTextContent('Draft PR #128 opened');
    expect(pullRequest()).toHaveTextContent('checks passed');
    for (const action of ['Open PR', 'Review', 'Watch PR and merge'])
      expect(within(pullRequest()!).getByText(action)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Review the result/ })).toHaveAttribute(
      'aria-current',
      'step',
    );

    await advance(HOLD_MS + 1000);
    expect(playing()).toBe(1);
    expect(message()).toHaveAttribute('data-in', 'false');
  });

  it('holds the finished task while the pointer rests on it', async () => {
    render(<LandingPage />);
    await advance(0);
    const total = STAGES.reduce<number>((sum, stage) => sum + stageDuration(EXAMPLES[0], stage), 0);
    await advance(1100 + total + 200);
    expect(row()).toHaveAttribute('data-state', 'opened');

    fireEvent.pointerEnter(demo(), { pointerType: 'mouse' });
    await advance(HOLD_MS * 3);
    expect(playing()).toBe(0);

    fireEvent.pointerLeave(demo());
    await advance(HOLD_MS + 1000);
    expect(playing()).toBe(1);
  });

  it('shows the agent again when a replay lands on its name mid-fade', async () => {
    render(<LandingPage />);
    await advance(SECOND_CHOSEN);
    const fading = () => demo().querySelectorAll('[data-fading="true"]').length;

    // The second example picks another agent, whose name replaces the first's
    // in the box's bar: up to shortly before the choice, then in steps well
    // inside the name's fade.
    const chosen = beatTime(1, (patch) => patch.agent !== undefined);
    await advance(CHOSEN_STARTS + chosen - 100);
    expect(fading()).toBe(0);
    for (let elapsed = 0; fading() === 0; elapsed += 10) {
      if (elapsed > 2000) throw new Error('the agent was never chosen');
      await advance(10);
    }

    // Replaying the first step goes back to the agent before the swap happens.
    fireEvent.click(screen.getByRole('button', { name: /Give it a task/ }));
    await advance(600);
    expect(fading()).toBe(0);
  });

  it('replays one stage when its step is chosen and stops there, where a visitor can switch the workspace view with a pointer or the keyboard', async () => {
    render(<LandingPage />);
    await advance(2000);

    fireEvent.click(screen.getByRole('button', { name: /Review the result/ }));
    await advance(50);
    expect(row()).toHaveAttribute('data-state', 'hidden');

    await advance(stageDuration(EXAMPLES[0], 2));
    expect(row()).toHaveAttribute('data-state', 'opened');

    // Chosen by hand, it does not move on by itself (checked before focus enters the
    // workspace views below, which would hold it too).
    await advance(HOLD_MS * 2);
    expect(row()).toHaveAttribute('data-state', 'opened');
    expect(playing()).toBe(0);

    expect(screen.queryByRole('img', { name: /Cloud Agent/ })).not.toBeInTheDocument();
    const views = within(demo()).getByRole('tablist', { name: 'Workspace views' });
    const tab = (name: string) => within(views).getByRole('tab', { name });
    expect(
      within(views)
        .getAllByRole('tab')
        .map((element) => element.textContent),
    ).toEqual(['Git2', 'Terminal', 'Files']);
    expect(tab('Git')).toHaveAccessibleName('Git');
    const selected = () => within(views).getByRole('tab', { selected: true });
    const panel = () => within(demo()).getByRole('tabpanel');

    fireEvent.click(tab('Files'));
    expect(selected()).toHaveTextContent('Files');
    expect(panel()).toHaveAccessibleName('Files');
    expect(panel()).toHaveTextContent('csv.test.ts');
    expect(tab('Files')).toHaveAttribute('tabindex', '0');
    expect(tab('Git')).toHaveAttribute('tabindex', '-1');

    act(() => tab('Files').focus());
    // Alt and an arrow are the browser's Back and Forward.
    expect(fireEvent.keyDown(tab('Files'), { key: 'ArrowLeft', altKey: true })).toBe(true);
    expect(tab('Files')).toHaveFocus();
    fireEvent.keyDown(tab('Files'), { key: 'ArrowRight' });
    expect(selected()).toHaveTextContent('Git');
    expect(tab('Git')).toHaveFocus();
    expect(panel()).toHaveAccessibleName('Git');
    expect(panel()).toHaveTextContent('agent/csv-export-tests');
    expect(panel()).toHaveTextContent('2 changed files');
    fireEvent.keyDown(tab('Git'), { key: 'ArrowRight' });
    expect(tab('Terminal')).toHaveFocus();
    expect(selected()).toHaveTextContent('Terminal');
    expect(panel()).toHaveAccessibleName('Terminal');
    fireEvent.keyDown(tab('Terminal'), { key: 'ArrowLeft' });
    expect(tab('Git')).toHaveFocus();
    fireEvent.keyDown(tab('Git'), { key: 'End' });
    expect(selected()).toHaveTextContent('Files');
    expect(tab('Files')).toHaveFocus();
    fireEvent.keyDown(tab('Files'), { key: 'Home' });
    expect(selected()).toHaveTextContent('Git');
  });

  it('holds the finished task while keyboard focus is in it', async () => {
    render(<LandingPage />);
    await advance(0);
    const total = STAGES.reduce<number>((sum, stage) => sum + stageDuration(EXAMPLES[0], stage), 0);
    await advance(1100 + total + 200);
    expect(row()).toHaveAttribute('data-state', 'opened');

    const tab = within(demo()).getByRole('tab', { selected: true });
    act(() => tab.focus());
    await advance(HOLD_MS * 3);
    expect(playing()).toBe(0);

    act(() => tab.blur());
    await advance(HOLD_MS + 1000);
    expect(playing()).toBe(1);
  });

  it('says in plain words what each step of each task shows', async () => {
    render(<LandingPage />);
    await advance(2000);

    const controls = document.querySelector<HTMLElement>('[data-demo="controls"]')!;
    // The two tasks play in turn, so the steps are the only buttons.
    const steps = () =>
      within(controls)
        .getAllByRole('button')
        .map((button) => button.textContent);
    expect(steps()).toEqual([
      'Give it a task Describe the task in your own words.',
      'Follow the work The agent remembers your rule, writes the code and runs the tests.',
      'Review the result Look over the changes, then ask for a pull request.',
    ]);

    await advance(SECOND_CHOSEN - 2000 + 1000);
    expect(playing()).toBe(1);
    expect(steps()).toEqual([
      'Give it a task Start with a rough draft. Improve prompt turns it into a clear request.',
      'Follow the work This time it’s OpenCode, and it already knows the rule you gave Claude Code.',
      'Review the result Check the result against what you asked for.',
    ]);
  });

  it('shows each task in turn on “See it work” to a visitor who wants no motion', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query.includes('reduce'),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    try {
      render(<LandingPage />);
      await advance(100);
      expect(playing()).toBe(0);
      const see = screen.getByRole('button', { name: 'See it work' });
      // Out of view, the first task is brought into view, not passed over.
      const scroll = vi.fn();
      demo().scrollIntoView = scroll;
      const place = vi
        .spyOn(demo(), 'getBoundingClientRect')
        .mockReturnValue({ top: window.innerHeight, bottom: window.innerHeight + 400 } as DOMRect);
      fireEvent.click(see);
      await advance(100);
      expect(scroll).toHaveBeenCalledOnce();
      expect(playing()).toBe(0);
      place.mockRestore();
      for (const next of [1, 0]) {
        fireEvent.click(see);
        await advance(100);
        expect(playing()).toBe(next);
        expect(row()).toHaveAttribute('data-state', 'opened');
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('names the configured application in the demo workspace and the header', async () => {
    render(
      <SiteConfigProvider
        config={{ branding: { ...NEUTRAL_SITE_CONFIG.branding, appName: 'Free Agent' } }}
      >
        <LandingPage />
      </SiteConfigProvider>,
    );
    await advance(0);
    expect(
      screen.getByRole('group', {
        name: 'The Free Agent workspace: a task list, the chat with the agent, and the changes it made',
      }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: /Cloud Agent/ })).not.toBeInTheDocument();
    expect(screen.getByRole('banner')).toHaveTextContent('Free Agent');
  });

  it('names the organization that runs the deployment above the headline', async () => {
    const config = (orgName: string, orgUrl: string) => ({
      branding: { ...NEUTRAL_SITE_CONFIG.branding, orgName, orgUrl },
    });
    const { unmount } = render(
      <SiteConfigProvider config={config('Example Lab', 'https://lab.example/')}>
        <LandingPage />
      </SiteConfigProvider>,
    );
    await advance(0);

    const hero = screen.getByRole('region', { name: /Free coding agents/ });
    const link = within(hero).getByRole('link', { name: 'Example Lab' });
    expect(link).toHaveAttribute('href', 'https://lab.example/');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    unmount();

    render(
      <SiteConfigProvider config={config('Example Lab', '')}>
        <LandingPage />
      </SiteConfigProvider>,
    );
    await advance(0);
    const named = screen.getByRole('region', { name: /Free coding agents/ });
    expect(within(named).getByText('Example Lab')).toBeInTheDocument();
    expect(within(named).queryByRole('link', { name: 'Example Lab' })).not.toBeInTheDocument();
  });
});
