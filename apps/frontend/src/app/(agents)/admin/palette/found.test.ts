import { describe, expect, it } from 'vitest';

import { ADMIN_SECTION_GROUPS } from '@/components/features/admin/adminSections';
import { configurationOf } from '@/test/settings';

import { FOUND, isNamed } from './bestFirst';
import { pagesFound, wordsOfPage } from './pagesFound';
import { settingsIn } from './settingsFound';

describe('what is typed', () => {
  it('names a thing by the beginnings of the words in its name, also after a `_`', () => {
    expect(isNamed(['jules_marsh'], 'mar')).toBe(true);
    expect(isNamed(['Jules Marsh'], 'mar ju')).toBe(true);
    expect(isNamed([undefined, 'jules.marsh'], 'jules.marsh')).toBe(true);
    expect(isNamed(['Tamar'], 'mar')).toBe(false);
    expect(isNamed(['Jules Marsh'], 'mar tamar')).toBe(false);
    expect(isNamed(['Jules Marsh'], ' . ')).toBe(false);
  });
});

describe('the pages that the console’s search finds', () => {
  const names = (asked: string) => pagesFound(asked).map(({ label }) => label);

  it('are those of the sidebar while nothing is typed', () => {
    const sections = ADMIN_SECTION_GROUPS.flatMap((group) => group.sections);
    expect(pagesFound('').map(({ href }) => href)).toEqual(sections.map(({ href }) => href));
  });

  it('have words of their own in English and in Chinese', () => {
    for (const { key } of ADMIN_SECTION_GROUPS.flatMap((group) => group.sections))
      expect(wordsOfPage(key), key).toHaveLength(2);
    expect(names('服务器')[0]).toBe('Servers');
    expect(names('审计')).toEqual(['Audit log']);
    expect(names('approval')).toContain('Users');
    expect(names('团队')).toEqual(['Teams']);
  });

  it('tell a page from the settings of the same name', () => {
    expect(pagesFound('sandboxes').map(({ label, kind }) => [label, kind])).toEqual([
      ['Sandboxes', 'Infrastructure'],
      ['Sandboxes settings', 'Settings'],
    ]);
    expect(names('models settings')).toEqual(['Models settings']);
  });

  it('have `_` and `%` only where they are typed', () => {
    expect(names('se_')).toEqual([]);
    expect(names('s_m')).toEqual([]);
    expect(names('m%r')).toEqual([]);
    expect(names('s m')).not.toEqual([]);
  });

  it('include a page of the settings by other words for it', () => {
    const page = { label: 'Auto-scaling settings', href: '/admin/settings/auto-scaling' };
    expect(pagesFound('自动扩缩容')).toEqual([{ ...page, kind: 'Settings' }]);
    expect(names('auto-scaling')).toEqual([page.label]);
  });

  it('begin with the one whose name begins with what is typed, and are six at most', () => {
    // Users has the letters too.
    expect(names('se').slice(0, 2)).toEqual(['Settings', 'Servers']);
    expect(names('settings')[0]).toBe('Settings');
    expect(names('settings')).toHaveLength(FOUND);
    expect(names('  ')).toEqual([]);
    expect(names('no such page')).toEqual([]);
  });
});

describe('the settings that the console’s search finds', () => {
  const rows = (asked: string, states?: Parameters<typeof configurationOf>[0]) =>
    settingsIn(configurationOf(states))(asked);

  it('say where they stand, and lead there', () => {
    expect(rows('memory')).toEqual([
      {
        label: 'Memory',
        former: undefined,
        kind: 'Sandboxes settings › Size',
        href: '/admin/settings/sandboxes#sandbox_memory_mib',
      },
    ]);
    expect(rows('Application name')[0]).toMatchObject({
      label: 'Service name',
      former: 'Application name',
    });
  });

  it('are found by the names that the form of auto-scaling had', () => {
    for (const asked of ['Minimum hosts', 'minimum'])
      expect(rows(asked)[0], asked).toMatchObject({
        label: 'Fewest servers',
        former: 'Minimum hosts',
        href: '/admin/settings/auto-scaling#min_hosts',
      });
    expect(rows('Maximum hosts')[0]).toMatchObject({ label: 'Most servers' });
  });

  it('are first those with a name that begins with what is typed', () => {
    const labels = rows('log').map(({ label, former }) => `${label} ${former ?? ''}`);
    expect(labels[0]).toMatch(/\blog/i);
    expect(labels.at(-1)).toMatch(/\Blog/i);
  });

  it('have an id with its `_`, and not the parts of one apart', () => {
    expect(rows('smtp_password')[0].href).toMatch(/#accounts\.(smtp_password|email_provider)$/);
    expect(rows('max_running')[0].label).toBe('Running turns');
    expect(rows('smtp password')).not.toEqual([]);
    expect(rows('password_smtp')).toEqual([]);
    expect(rows('s_m%')).toEqual([]);
  });

  it('are what has to be changed first, by the saved values', () => {
    const region = 'accounts.tencent_ses_region';
    expect(rows(region)[0].href).toBe('/admin/settings/messages#accounts.email_provider');
    const provider = { 'application/accounts.email_provider': { value: 'tencent_ses' } };
    expect(rows(region, provider)[0].href).toBe(`/admin/settings/messages#${region}`);
  });

  it('go by what the settings on screen have, which may not be saved', () => {
    const region = 'accounts.tencent_ses_region';
    const chosen = ({ key }: { key: string }) =>
      key === 'accounts.email_provider' ? 'tencent_ses' : undefined;
    const [found] = settingsIn(configurationOf(), chosen)(region);
    expect(found.href).toBe(`/admin/settings/messages#${region}`);
  });

  it('name the page of what has left the settings', () => {
    expect(rows('Codex agent version')).toContainEqual({
      label: 'Codex',
      kind: 'Agents',
      href: '/admin/agents#agent-version-codex',
    });
    expect(rows('Admin tokens')[0]).toEqual({
      label: 'Admin tokens',
      kind: 'Security',
      href: '/admin/security#admin-tokens',
    });
  });

  it('do not have a page of the settings, which is among the pages', () => {
    const found = rows('auto-scaling');
    expect(found[0]).toMatchObject({
      label: 'Auto-scaling',
      kind: 'Auto-scaling settings › Pool',
      href: '/admin/settings/auto-scaling#enabled',
    });
    expect(found.filter(({ label }) => label.startsWith('Auto-scaling'))).toHaveLength(1);
    expect(rows('grow shrink')[0]).toMatchObject({ label: 'Auto-scaling' });
  });

  it('lead to the settings of new servers', () => {
    const [found] = rows('Floating IP network');
    expect(found).toEqual({
      label: 'Floating IP network',
      kind: 'Servers settings › Chameleon',
      href: '/admin/settings/servers#chameleon.public_network',
    });
    expect(rows('blocked networks')[0].href).toBe(
      '/admin/settings/servers#server_setup.protected_cidrs',
    );
  });

  it('lead to a setting that applies with the saved values, else to what to change first', () => {
    const at = '/admin/settings/auto-scaling';
    const hrefs = (asked: string, provider: string) =>
      rows(asked, { 'autoscaling/provider_id': { value: provider } })
        .map(({ href }) => href)
        .filter((href) => href.startsWith(at));
    expect(hrefs('chameleon.image', 'chameleon')).toContain(`${at}#chameleon.image`);
    expect(hrefs('chameleon.image', 'cloudlab')).toEqual([`${at}#provider_id`]);
    expect(hrefs('auto-scaling project', 'cloudlab')).toContain(`${at}#cloudlab.group`);
    expect(hrefs('auto-scaling project', 'chameleon')).toEqual([`${at}#provider_id`]);
  });

  it('are six at most', () => {
    expect(rows('limit')).toHaveLength(FOUND);
  });
});
