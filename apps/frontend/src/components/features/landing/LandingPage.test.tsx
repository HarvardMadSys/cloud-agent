// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { getAuthOptions, type AuthOptions } from '@/lib/api/accounts';
import { loadDictionary } from '@/lib/i18n/translate';
import { LandingPage } from './LandingPage';
import { EXAMPLES, STAGES, stageBeats, stageDuration, type DemoFrame } from './demoScript';
import { HOLD_MS } from './useDemoPlayer';

// Chinese loads on demand, and these tests read it synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

vi.mock('@/lib/api/accounts', async (original) => ({
  ...(await original<typeof import('@/lib/api/accounts')>()),
  getAuthOptions: vi.fn(),
}));

function options(changes: Partial<AuthOptions> = {}): AuthOptions {
  return {
    signup_enabled: true,
    phone_signup_enabled: false,
    email_delivery: true,
    require_email_verification: true,
    phone: { enabled: false, default_country_code: '', allowed_prefixes: [] },
    turnstile_site_key: '',
    terms_url: '',
    terms_text: '',
    setup_required: false,
    max_accounts_per_browser: 5,
    ...changes,
  };
}

const demo = () => screen.getByRole('group', { name: /Cloud Agent/ });
const row = () => demo().querySelector('[data-demo="pr-row"]');
const message = () => demo().querySelector('[data-demo="message"]');
const composer = () => demo().querySelector('[data-demo="composer"]');
const suggestion = () => demo().querySelector('[data-demo="suggestion"]');
const rewrite = () => demo().querySelector('[data-demo="rewrite"]');
/** A chosen example starts asking once the old one has faded out and the new one settled. */
const CHOSEN_STARTS = 700;

/** How long after its first stage starts the example at `index` lands the first matching beat. */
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

    const hero = screen.getByRole('region', { name: /Agents learn/ });
    expect(within(hero).getByRole('heading', { level: 1 })).toHaveTextContent(
      'Agents learn.So do you.',
    );
    // With no organization configured, the line above the headline says what the product is.
    expect(within(hero).getByText('A cloud workspace for coding agents')).toBeInTheDocument();
    // The lede credits the course the portrait's lessons come from, in a new tab.
    const course = within(hero).getByRole('link', { name: 'Harvard CS2680' });
    expect(course).toHaveAttribute('href', 'https://cs2680.com');
    expect(course).toHaveAttribute('target', '_blank');
    expect(course.closest('p')).toHaveTextContent(
      'your portrait teaches you to direct them better, with lessons from Harvard CS2680.',
    );
    expect(within(hero).getByRole('link', { name: 'Sign up' })).toHaveAccessibleDescription(
      'An admin reviews access after sign-up.',
    );
    const nav = screen.getByRole('navigation', { name: 'Account' });
    expect(within(nav).getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
    expect(within(nav).getByRole('link', { name: 'Sign up' })).toHaveAttribute('href', '/signup');
    const agents = screen.getByRole('region', { name: 'Supported agents' });
    for (const name of ['Claude Code', 'Codex', 'pi', 'OpenCode', 'Kilo Code'])
      expect(within(agents).getByText(name)).toBeInTheDocument();
    // What sets the list apart: the agents share one memory.
    expect(agents).toHaveTextContent('Five agents. One memory.');
  });

  it('gives each feature the hero names a section, then the sandbox and what is free', async () => {
    render(<LandingPage />);
    await advance(0);

    const memory = screen.getByRole('region', { name: /Say it once/ });
    expect(memory).toHaveTextContent('01 / Auto-memory');
    for (const name of ['Memory it manages itself', 'Your memories, in every request'])
      expect(within(memory).getByRole('heading', { level: 3, name })).toBeInTheDocument();
    const agentability = screen.getByRole('region', { name: /directing agents/ });
    expect(agentability).toHaveTextContent('02 / Agentability');
    for (const name of ['A portrait to improve your agentability', 'A draft becomes a full prompt'])
      expect(within(agentability).getByRole('heading', { level: 3, name })).toBeInTheDocument();
    // The portrait's lessons come from the course the hero credits.
    expect(agentability).toHaveTextContent('Drawing on lessons from Harvard CS2680');
    expect(screen.getByRole('region', { name: /Keep the sandbox/ })).toHaveTextContent(
      'from any device',
    );
    const free = screen.getByRole('region', { name: /Free sandboxes/ });
    for (const name of ['No machine to set up', 'No API key needed'])
      expect(within(free).getByRole('heading', { level: 3, name })).toBeInTheDocument();
    // The page is the same on every deployment, so free inference says where it holds.
    expect(free).toHaveTextContent('Where the deployment provides models');
  });

  it('thanks the organizations that support the project, each linked in a new tab', async () => {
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
    }
  });

  it('leads with what agents learn and how you get better, then the sandbox, then what is free', async () => {
    render(<LandingPage />);
    await advance(0);

    const order = [/Say it once/, /directing agents/, /Keep the sandbox/, /Free sandboxes/];
    const regions = screen.getAllByRole('region');
    const places = order.map((name) => regions.indexOf(screen.getByRole('region', { name })));
    expect(places.every((place) => place >= 0)).toBe(true);
    expect(places).toEqual([...places].sort((a, b) => a - b));
  });

  it('opens on the new-task screen, with the portrait and a suggestion for the next request', async () => {
    render(<LandingPage />);
    await advance(0);

    expect(message()).toHaveAttribute('data-in', 'false');
    expect(within(demo()).getByText('What should the agent do?')).toBeInTheDocument();
    expect(suggestion()).toHaveTextContent('Suggestions for your next request');
    expect(suggestion()).toHaveTextContent('Make success explicit');
    // The first example states its rule; it is not the one that follows the suggestion.
    expect(suggestion()).toHaveAttribute('data-lit', 'false');
  });

  it('saves the rule the first task states as a memory, then runs it', async () => {
    render(<LandingPage />);
    await advance(0);
    const first = EXAMPLES[0];

    // Every line is laid out from the start; what counts is that the steps ran.
    const step = (text: string) => within(demo()).getByText(text).closest('li');
    expect(step('memory_save')).toHaveAttribute('data-started', 'false');

    await advance(1100 + stageDuration(first, 0) + stageDuration(first, 1) + 300);
    expect(step('memory_save')).toHaveAttribute('data-done', 'true');
    expect(step('memory_save')).toHaveTextContent('saved');
    expect(step('Run make check before every commit')).toBe(step('memory_save'));
    // The rule's command, run as the last step (the answer quotes it too).
    const ran = within(demo())
      .getAllByText('make check')
      .map((element) => element.closest('li'));
    expect(ran.find(Boolean)).toHaveAttribute('data-done', 'true');
    expect(within(demo()).getByText(/I saved your rule as a memory/)).toBeInTheDocument();
  });

  it('lights the suggestion while the example that follows it is asked', async () => {
    render(<LandingPage />);
    await advance(2000);
    fireEvent.click(screen.getByRole('button', { name: 'Agentability' }));
    const focused = beatTime(1, (patch) => patch.focus === true);

    await advance(CHOSEN_STARTS + focused + 600);
    expect(suggestion()).toHaveAttribute('data-lit', 'true');
    expect(suggestion()).toHaveTextContent('Make success explicit');
    expect(composer()).toHaveTextContent('pull the');

    await advance(stageDuration(EXAMPLES[1], 0) - focused);
    expect(message()).toHaveTextContent('Success criteria: tests show the helper gives up');
    expect(suggestion()).toHaveAttribute('data-lit', 'false');
  });

  it('rewrites the draft into a full prompt with the success check, which is what is sent', async () => {
    render(<LandingPage />);
    await advance(2000);
    const second = EXAMPLES[1];
    fireEvent.click(screen.getByRole('button', { name: 'Agentability' }));
    const pressed = beatTime(1, (patch) => patch.rewrite === 'pressed');
    const done = beatTime(1, (patch) => patch.rewrite === 'done');

    // The draft is typed in full, under the lit suggestion; Rewrite prompt is not pressed yet.
    await advance(CHOSEN_STARTS + pressed - 150);
    expect(composer()).toHaveTextContent(second.draft ?? '');
    expect(composer()).not.toHaveTextContent('Success criteria');
    expect(suggestion()).toHaveAttribute('data-lit', 'true');
    expect(rewrite()).toHaveAttribute('data-state', 'idle');
    expect(suggestion()?.parentElement).toHaveAttribute('data-compact', 'false');

    await advance(150 + 170 + 100);
    expect(rewrite()).toHaveAttribute('data-state', 'busy');
    expect(rewrite()).toHaveTextContent('Rewriting…');

    await advance(done - pressed - 170);
    expect(rewrite()).toHaveAttribute('data-state', 'done');
    expect(rewrite()).toHaveTextContent('Prompt rewritten. Review it before sending.');
    expect(composer()).toHaveTextContent('Objective: pull the duplicated retry logic');
    expect(composer()).toHaveTextContent(
      'Success criteria: tests show the helper gives up after 3 attempts.',
    );
    // Nothing is sent until the rewrite has been read, with the suggestion it
    // follows still in view: the new-task screen makes room for the longer prompt.
    expect(message()).toHaveAttribute('data-in', 'false');
    expect(suggestion()).toHaveAttribute('data-lit', 'true');
    expect(suggestion()?.parentElement).toHaveAttribute('data-compact', 'true');

    await advance(stageDuration(second, 0) - done + 300);
    expect(message()).toHaveAttribute('data-in', 'true');
    // Sent as rewritten, a section to a line.
    expect(message()).toHaveTextContent(second.prompt, { normalizeWhitespace: false });
    expect(message()?.querySelector('b')).toHaveTextContent('Objective:');
    expect(message()).not.toHaveTextContent(second.draft ?? '');
    expect(rewrite()).toHaveAttribute('data-state', 'idle');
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
      'Agent 会学习，你也会进步。',
    );
    expect(screen.getByRole('button', { name: '自动记忆' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getAllByRole('link', { name: '注册' })[0]).toHaveAttribute('href', '/signup');
    expect(message()).toHaveTextContent(
      '给 CSV 导出补上测试，包括空文件的情况。以后每次提交前都先跑 make check。',
    );
    expect(within(demo()).getByText('下一次请求的改进建议')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /说一次/ })).toHaveTextContent('自己管理的记忆');
    expect(screen.getByRole('region', { name: /驾驭 Agent/ })).toHaveTextContent('哈佛 CS2680');
    expect(screen.getByRole('region', { name: '支持的 Agent' })).toHaveTextContent(
      '五个 Agent，共用一份记忆。',
    );
    expect(screen.getByRole('region', { name: /沙箱免费/ })).toHaveTextContent('部署提供模型时');
    expect(screen.getByRole('region', { name: '感谢以下机构的支持' })).toHaveTextContent('NVIDIA');
  });

  it('does not flash a Sign in hero CTA while account options are still loading', async () => {
    let resolveOptions!: (value: AuthOptions) => void;
    vi.mocked(getAuthOptions).mockReturnValue(
      new Promise((resolve) => {
        resolveOptions = resolve;
      }),
    );
    render(<LandingPage />);

    // Only the header's Sign in link is present while options are in flight;
    // the hero and closing CTAs wait rather than flashing Sign in and flipping to Sign up.
    expect(screen.getAllByRole('link', { name: 'Sign in' })).toHaveLength(1);
    expect(screen.queryByRole('link', { name: 'Sign up' })).not.toBeInTheDocument();

    await act(async () => {
      resolveOptions(options({ signup_enabled: true }));
    });
    expect(screen.getAllByRole('link', { name: 'Sign up' }).length).toBeGreaterThanOrEqual(2);
  });

  it('plays a task through to an opened draft pull request, then moves to the next example', async () => {
    render(<LandingPage />);
    await advance(0);
    const first = EXAMPLES[0];

    expect(message()).toHaveAttribute('data-in', 'false');
    expect(screen.getByRole('button', { name: 'Auto-memory' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    // The opening delay, then the task is asked and sent.
    await advance(1100 + stageDuration(first, 0) + 300);
    expect(message()).toHaveAttribute('data-in', 'true');
    expect(message()).toHaveTextContent(first.prompt);

    await advance(stageDuration(first, 1) + stageDuration(first, 2));
    expect(row()).toHaveAttribute('data-state', 'opened');
    expect(screen.getByRole('button', { name: /Review the result/ })).toHaveAttribute(
      'aria-current',
      'step',
    );

    // After the pause, the next example starts on its own.
    await advance(HOLD_MS + 1000);
    expect(screen.getByRole('button', { name: 'Agentability' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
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
    expect(screen.getByRole('button', { name: 'Auto-memory' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    fireEvent.pointerLeave(demo());
    await advance(HOLD_MS + 1000);
    expect(screen.getByRole('button', { name: 'Agentability' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('replays one stage when its step is chosen, and stops there', async () => {
    render(<LandingPage />);
    await advance(2000);

    fireEvent.click(screen.getByRole('button', { name: /Review the result/ }));
    await advance(50);
    // The jump lands on the end of the previous stage: the work is done, no PR yet.
    expect(row()).toHaveAttribute('data-state', 'hidden');

    await advance(stageDuration(EXAMPLES[0], 2));
    expect(row()).toHaveAttribute('data-state', 'opened');

    // Chosen by hand, it does not move on by itself.
    await advance(HOLD_MS * 2);
    expect(row()).toHaveAttribute('data-state', 'opened');
    expect(screen.getByRole('button', { name: 'Auto-memory' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('shows the task title again when a replay lands on it mid-fade', async () => {
    render(<LandingPage />);
    await advance(0);
    const fading = () => demo().querySelectorAll('[data-fading="true"]').length;

    // Up to the moment the task is sent and its title starts to replace "New task".
    for (let elapsed = 0; message()?.getAttribute('data-in') !== 'true'; elapsed += 10) {
      if (elapsed > 20_000) throw new Error('the task was never sent');
      await advance(10);
    }
    expect(fading()).toBeGreaterThan(0);

    // Replaying the first step goes back to "New task" before the swap happens.
    fireEvent.click(screen.getByRole('button', { name: /Give it a task/ }));
    await advance(1000);
    expect(fading()).toBe(0);
  });

  it('lets a visitor switch the workspace view with a pointer or the keyboard', async () => {
    render(<LandingPage />);
    await advance(2000);
    // Held on the finished task, which stays put once chosen by hand.
    fireEvent.click(screen.getByRole('button', { name: /Review the result/ }));
    await advance(stageDuration(EXAMPLES[0], 2) + 50);

    // The demo is a labelled group, not an image, so its tabs are exposed.
    expect(screen.queryByRole('img', { name: /Cloud Agent/ })).not.toBeInTheDocument();
    const views = within(demo()).getByRole('tablist', { name: 'Workspace views' });
    const tab = (name: string) => within(views).getByRole('tab', { name });
    expect(
      within(views)
        .getAllByRole('tab')
        .map((element) => element.textContent),
    ).toEqual(['Changes', 'Files', 'Terminal']);
    const selected = () => within(views).getByRole('tab', { selected: true });
    const panel = () => within(demo()).getByRole('tabpanel');

    fireEvent.click(tab('Files'));
    expect(selected()).toHaveTextContent('Files');
    expect(panel()).toHaveAccessibleName('Files');
    expect(panel()).toHaveTextContent('csv.test.ts');
    // One tab stop for the list: the selected tab.
    expect(tab('Files')).toHaveAttribute('tabindex', '0');
    expect(tab('Changes')).toHaveAttribute('tabindex', '-1');

    act(() => tab('Files').focus());
    fireEvent.keyDown(tab('Files'), { key: 'ArrowRight' });
    expect(selected()).toHaveTextContent('Terminal');
    expect(tab('Terminal')).toHaveFocus();
    expect(panel()).toHaveAccessibleName('Terminal');
    fireEvent.keyDown(tab('Terminal'), { key: 'ArrowRight' });
    expect(tab('Changes')).toHaveFocus();
    expect(selected()).toHaveTextContent('Changes');
    fireEvent.keyDown(tab('Changes'), { key: 'ArrowLeft' });
    expect(tab('Terminal')).toHaveFocus();
    fireEvent.keyDown(tab('Terminal'), { key: 'Home' });
    expect(selected()).toHaveTextContent('Changes');
    fireEvent.keyDown(tab('Changes'), { key: 'End' });
    expect(selected()).toHaveTextContent('Terminal');
    expect(tab('Terminal')).toHaveFocus();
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
    expect(screen.getByRole('button', { name: 'Auto-memory' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    act(() => tab.blur());
    await advance(HOLD_MS + 1000);
    expect(screen.getByRole('button', { name: 'Agentability' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('switches to the chosen feature, and says what it does at each step', async () => {
    render(<LandingPage />);
    await advance(2000);

    const features = screen.getByRole('group', { name: 'Watch a feature' });
    expect(
      within(features)
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-pressed')),
    ).toEqual(['true', 'false']);
    const agentability = within(features).getByRole('button', { name: 'Agentability' });
    expect(agentability).toHaveAccessibleDescription(
      'Your portrait tells you what your requests miss.',
    );
    const giveTask = () => screen.getByRole('button', { name: /Give it a task/ });
    expect(giveTask()).toHaveAccessibleName(
      /Give it a task\s*The task states a rule: run make check before every commit\./,
    );

    fireEvent.click(agentability);
    await advance(1000);
    expect(agentability).toHaveAttribute('aria-pressed', 'true');
    expect(giveTask()).toHaveAccessibleName(
      /Give it a task\s*Your portrait’s tip asks for a success check\. Rewrite prompt adds it to the draft\./,
    );
    // The memory Claude Code saved in the first example, followed on another agent.
    expect(screen.getByRole('button', { name: /Follow the work/ })).toHaveAccessibleName(
      /OpenCode runs make check unasked: the rule Claude Code saved applies to every agent\./,
    );
    await advance(stageDuration(EXAMPLES[1], 0) + 500);
    expect(message()).toHaveTextContent(EXAMPLES[1].prompt, { normalizeWhitespace: false });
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

    const hero = screen.getByRole('region', { name: /Agents learn/ });
    const link = within(hero).getByRole('link', { name: 'Example Lab' });
    expect(link).toHaveAttribute('href', 'https://lab.example/');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    // The organization takes the place of the generic line.
    expect(within(hero).queryByText('A cloud workspace for coding agents')).not.toBeInTheDocument();
    unmount();

    // Named without an address, it is plain text.
    render(
      <SiteConfigProvider config={config('Example Lab', '')}>
        <LandingPage />
      </SiteConfigProvider>,
    );
    await advance(0);
    const named = screen.getByRole('region', { name: /Agents learn/ });
    expect(within(named).getByText('Example Lab')).toBeInTheDocument();
    expect(within(named).queryByRole('link', { name: 'Example Lab' })).not.toBeInTheDocument();
  });
});
