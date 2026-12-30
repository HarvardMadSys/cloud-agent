import { describe, expect, it } from 'vitest';

import { idOf } from '@/components/features/admin/values/words';
import { configurationOf } from '@/test/settings';

import { catalogueOf, hrefIn } from './catalogue';
import { findSettings, type Found } from './searchSettings';
import { SEARCH_PLACES, WORDS_OF_TITLES } from './searchWords';

const catalogue = catalogueOf(configurationOf(), { names: new Map(), available: null });
const find = (query: string) => findSettings(catalogue, query, (field) => field);
const name = (hit: Found) => ('place' in hit ? hit.place.label : hit.field.key);
const keys = (query: string) => find(query).map(name);

describe('Find a setting', () => {
  it('finds every setting first by its id, its name and its former name', () => {
    for (const field of catalogue.fields) {
      const sameName = (text: string) =>
        find(text)
          .filter((hit) => 'field' in hit)
          .slice(0, 8)
          .map((hit) => 'field' in hit && idOf(hit.field));
      expect(keys(field.key), field.key).toContain(field.key);
      expect(sameName(field.label), field.label).toContain(idOf(field));
      if (field.former) expect(sameName(field.former), field.former).toContain(idOf(field));
    }
  });

  it('says the former name only where the search named that', () => {
    const { label, former, key } = catalogue.fields.find(
      (field) => field.key === 'turns.max_running_per_user',
    )!;
    expect(find(former!)[0]).toMatchObject({ field: { key }, former });
    expect(find(label)[0]).toMatchObject({ field: { key }, former: undefined });
  });

  it('finds by the place, by the description and by environment variables', () => {
    expect(keys('limits per user running')).toContain('turns.max_running_per_user');
    expect(keys('AGENT_TERMINAL_MAX_SESSIONS')).toContain('terminal_max_sessions');
    expect(keys('AGENT_TERMINAL_IDLE_TTL_SECONDS')).toEqual(['terminal_idle_ttl_s']);
    expect(keys('code_verifier')).toEqual(['sign_in_provider.token_url', 'model_sign_in.key_url']);
    expect(keys('advanced mcp')).toContain('mcp_request_timeout_s');
    expect(keys('advanced')).not.toContain('site.app_name');
  });

  it('finds the subjects and groups, and what is no published setting, in Chinese too', () => {
    expect(keys('归档')).toContain('bucket');
    expect(keys('登录')).toContain('accounts.session_ttl_days');
    expect(keys('域名 白名单')).toContain('accounts.signup_domains');
    expect(keys('提供的模型')).toEqual(['Provided models']);
    expect(keys('令牌')).toEqual(['Admin tokens']);
    expect(keys('authorized_keys')).toEqual(['SSH key', 'SSH keys']);
    expect(keys('Codex')).toContain('Codex');
    expect(keys('agent versions')).toEqual(expect.arrayContaining(['Claude Code', 'Antigravity']));
  });

  it('finds the settings of an amount by its unit, with a number or without', () => {
    const having = (units: RegExp) =>
      catalogue.fields.filter(({ unit }) => units.test(unit ?? '')).map(({ key }) => key);
    const sizes = having(/^([KM]iB|bytes)$/);
    expect(sizes).not.toHaveLength(0);
    for (const asked of ['GB', 'gib', 'MB', '4 GB', '4GiB', '0.5 tb', '1,024 KiB'])
      expect(keys(asked).toSorted(), asked).toEqual(sizes.toSorted());
    for (const asked of ['cores', 'core', 'vCPU', 'CPU', '2 cores', '0.5 core', '2vcpus', '2 CPUs'])
      expect(keys(asked), asked).toEqual(expect.arrayContaining(having(/^millicores$/)));
    expect(keys('CPU')[0]).toBe('sandbox_cpu_millicores');
    expect(keys('memory 4 GB')).toEqual(['sandbox_memory_mib']);
  });

  it('takes a unit for one only as a whole word', () => {
    expect(keys('gi')).not.toContain('sandbox_memory_mib');
    expect(keys('4 gi')).toEqual([]);
    expect(keys('4 gibbons')).toEqual([]);
    expect(keys('2 corets')).toEqual([]);
  });

  it('answers with what has to be changed first for a setting that does not apply', () => {
    const provider = catalogue.fields.find(({ key }) => key === 'accounts.email_provider')!;
    const hits = findSettings(catalogue, 'smtp host', (field) =>
      field.key.startsWith('accounts.smtp_') ? provider : field,
    );
    expect(hits.map(name)).toEqual(['accounts.email_provider']);
  });

  it('leads to the form of a setting that has no row', () => {
    const rows = new Set(catalogue.fields);
    const inForms = catalogue.published.filter((field) => !rows.has(field));
    expect(inForms).not.toHaveLength(0);
    for (const field of inForms) {
      const { key, label, path } = field;
      const place = { label, path: path.join(' › '), href: hrefIn(catalogue, field) };
      for (const asked of [label, key, `${path.at(-1)} ${label}`])
        expect(find(asked), asked).toContainEqual({ place });
    }
    expect(keys('Lease length').slice(0, 2)).toEqual(['Lease length', 'Lease length']);
    expect(keys('CloudLab')).toEqual(
      expect.arrayContaining(['CloudLab defaults', 'Template name']),
    );
    // Found by its own words and by those of its form, it is one result.
    expect(find('SSH key').filter((hit) => name(hit) === 'SSH key')).toHaveLength(1);
  });

  it('finds a form by the names of its settings where the server does not publish them', () => {
    const { subjects, fields, published } = catalogue;
    const older = { subjects, fields, published: published.filter((one) => fields.includes(one)) };
    const labels = (query: string) => findSettings(older, query, (field) => field).map(name);
    expect(labels('floating ip')).toEqual(['Chameleon defaults']);
    expect(labels('template project')).toEqual(['CloudLab defaults']);
    expect(labels('blocked networks')).toEqual(['Server setup']);
    expect(labels('maximum hosts')).toEqual(['Auto-scaling settings']);
    // With them published, each is found itself and the form is not.
    expect(keys('floating ip')).not.toContain('Chameleon defaults');
    expect(keys('blocked networks')).toEqual(['Blocked networks']);
  });

  it('finds nothing for nothing', () => {
    expect(keys('  -- ')).toEqual([]);
    expect(keys('no such setting')).toEqual([]);
  });

  it('keeps its words for titles that are published', () => {
    const titles = new Set(
      catalogue.subjects.flatMap(({ title, groups, advanced }) => [
        title,
        ...[...groups, ...advanced].map((group) => group.title),
      ]),
    );
    expect(Object.keys(WORDS_OF_TITLES).filter((title) => !titles.has(title))).toEqual([]);
    // The agents have a page beside the settings.
    const subjects = new Set([...catalogue.subjects.map(({ title }) => title), 'Agents']);
    for (const { path } of SEARCH_PLACES) expect(subjects).toContain(path.split(' › ')[0]);
  });
});
