import { describe, expect, it } from 'vitest';

import { NEUTRAL_SITE_CONFIG, SiteConfigError, parseRuntimeSiteConfig } from './site';

const FULL_ENV = {
  AGENT_WEB_APP_NAME: 'Acme Agents',
  AGENT_WEB_ORG_NAME: 'Acme Research',
  AGENT_WEB_ORG_URL: 'https://acme.example/about',
  AGENT_WEB_STATUS_URL: 'https://status.acme.example/',
  AGENT_WEB_DOCS_URL: 'https://docs.acme.example/agents/',
  AGENT_WEB_CONTACT_URL: 'MAILTO:support@acme.example',
};

describe('parseRuntimeSiteConfig', () => {
  it('falls back to the neutral identity when nothing is configured or values are blank', () => {
    expect(parseRuntimeSiteConfig({})).toEqual(NEUTRAL_SITE_CONFIG);
    expect(
      parseRuntimeSiteConfig({
        AGENT_WEB_APP_NAME: '   ',
        AGENT_WEB_ORG_URL: '',
        AGENT_WEB_STATUS_URL: '  ',
      }),
    ).toEqual(NEUTRAL_SITE_CONFIG);
  });

  it('refuses an unparseable address instead of hiding the link', () => {
    for (const [name, value] of [
      ['AGENT_WEB_ORG_URL', 'not a url'],
      ['AGENT_WEB_STATUS_URL', 'status.example.test'],
      ['AGENT_WEB_DOCS_URL', 'docs.example.test'],
      ['AGENT_WEB_CONTACT_URL', 'support@example.test'],
      ['AGENT_WEB_CONTACT_URL', 'mailto:support@example.test?subject=Hi'],
    ]) {
      expect.soft(() => parseRuntimeSiteConfig({ [name]: value }), value).toThrow(SiteConfigError);
      expect.soft(() => parseRuntimeSiteConfig({ [name]: value }), value).toThrow(name);
    }
  });

  it('refuses an address that is not http(s)', () => {
    for (const [name, value] of [
      ['AGENT_WEB_ORG_URL', 'javascript:alert(1)'],
      ['AGENT_WEB_STATUS_URL', 'ftp://status.example.test/'],
      ['AGENT_WEB_DOCS_URL', 'javascript:alert(1)'],
      ['AGENT_WEB_CONTACT_URL', 'javascript:alert(1)'],
    ]) {
      expect
        .soft(() => parseRuntimeSiteConfig({ [name]: value }), name)
        .toThrow(/must be an http\(s\) URL/);
    }
  });

  it('exposes exactly the declared fields, whatever else is in the environment', () => {
    const sentinel = 'sentinel-do-not-publish';
    const site = parseRuntimeSiteConfig({
      ...FULL_ENV,
      AGENT_SESSION_SECRET: sentinel,
      AGENT_WEB_SOMETHING_NEW: sentinel,
      AGENT_WEB_APP_NAME_EXTRA: sentinel,
    });

    expect(site).toEqual({
      branding: {
        appName: 'Acme Agents',
        orgName: 'Acme Research',
        orgUrl: 'https://acme.example/about',
        statusUrl: 'https://status.acme.example/',
        docsUrl: 'https://docs.acme.example/agents/',
        contactUrl: 'mailto:support@acme.example',
      },
    });
    expect(Object.keys(site).sort()).toEqual(['branding']);
    expect(Object.keys(site.branding).sort()).toEqual([
      'appName',
      'contactUrl',
      'docsUrl',
      'orgName',
      'orgUrl',
      'statusUrl',
    ]);
    expect(JSON.stringify(site)).not.toContain(sentinel);
  });

  it('normalizes the deployment timestamp to UTC and reads the release commit', () => {
    expect(
      parseRuntimeSiteConfig({
        AGENT_DEPLOYMENT_SHA: ' abc1234 ',
        AGENT_WEB_DEPLOYED_AT: '2026-08-07T23:30:00-04:00',
      }).deployment,
    ).toEqual({ version: 'abc1234', deployedAt: '2026-08-08T03:30:00.000Z' });
  });

  it('rejects an invalid or ambiguous deployment date', () => {
    for (const date of ['not a date', '2026-08-07', '2026-08-07T12:00:00']) {
      expect
        .soft(() => parseRuntimeSiteConfig({ AGENT_WEB_DEPLOYED_AT: date }), date)
        .toThrow('AGENT_WEB_DEPLOYED_AT');
    }
  });
});
