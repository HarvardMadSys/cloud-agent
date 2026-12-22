import { describe, expect, it } from 'vitest';

import { agentApiBase } from './env';
import { NEUTRAL_SITE_CONFIG, parseSavedAppearance, withDeployment } from './site';

const saved = {
  branding: {
    appName: 'Admin configured app',
    orgName: 'Organization',
    orgUrl: 'https://example.com/about',
    statusUrl: '',
    docsUrl: 'https://docs.example.com/agents/',
    contactUrl: 'https://example.com/support',
  },
};

describe('saved public site settings', () => {
  it('keeps HTTPS and served portraits and drops every other image URL without losing the member', () => {
    const served = `/v1/agent/site-config/photos/${'0a'.repeat(32)}`;
    const shown = new Map([
      ['https://example.org/ada.jpg', 'https://example.org/ada.jpg'],
      [served, `${agentApiBase}${served}`],
    ]);
    for (const photoUrl of [
      ...shown.keys(),
      'http://example.org/ada.jpg',
      'javascript:alert(1)',
      // An image itself would be in the HTML of every page.
      'data:image/jpeg;base64,/9j/2Q==',
      'data:image/svg+xml;base64,PHN2Zy8+',
      'data:image/jpeg;base64,not-base64!',
      'data:image/jpeg;base64,',
      'https://user:pass@example.org/ada.jpg',
      `/${served}`,
      `${served}/../../../session/me`,
      `${served}?next=1`,
      '/v1/agent/site-config/photos/ada',
      '/v1/session/me',
    ]) {
      const config = parseSavedAppearance({
        ...saved,
        content: { team: [{ name: 'Ada', photoUrl }] },
      });
      const member = config?.content?.team[0];
      expect(member?.name).toBe('Ada');
      expect(member?.photoUrl).toBe(shown.get(photoUrl));
    }
  });

  it('refuses saved branding without its documentation or contact link', () => {
    const { docsUrl: _omitted, ...withoutDocs } = saved.branding;
    const { contactUrl: _alsoOmitted, ...withoutContact } = saved.branding;
    for (const branding of [withoutDocs, withoutContact]) {
      expect(parseSavedAppearance({ ...saved, branding })).toBeNull();
    }
  });

  it("keeps the deployment's site content, and none when it has none", () => {
    expect(parseSavedAppearance(saved)?.content).toBeUndefined();
    const content = {
      sourceUrl: 'https://github.com/acme/agent',
      team: [{ name: 'Ada', website: '', badge: { en: 'Lead' }, roles: [] }],
    };
    expect(parseSavedAppearance({ ...saved, content })?.content).toEqual(content);
    const odd = parseSavedAppearance({ ...saved, content: { sourceUrl: 'ftp://x', team: 'Ada' } });
    expect(odd?.content).toBeUndefined();
    expect(odd?.branding.appName).toBe('Admin configured app');
  });

  it('reads a contact link that is a page or one mail address', () => {
    for (const contactUrl of ['https://example.com/support', 'mailto:help@example.com']) {
      const site = parseSavedAppearance({ ...saved, branding: { ...saved.branding, contactUrl } });
      expect(site?.branding.contactUrl).toBe(contactUrl);
    }
  });

  it('rejects a contact link that could prefill a message or run script', () => {
    for (const contactUrl of [
      'javascript:alert(1)',
      'help@example.com',
      'mailto:help@example.com?subject=Hi',
      'mailto:a@example.com,b@example.com',
      42,
    ]) {
      expect(
        parseSavedAppearance({ ...saved, branding: { ...saved.branding, contactUrl } }),
      ).toBeNull();
    }
  });

  it('rejects a documentation link that is not an http(s) URL', () => {
    for (const docsUrl of ['javascript:alert(1)', 'docs.example.com', 42]) {
      expect(
        parseSavedAppearance({ ...saved, branding: { ...saved.branding, docsUrl } }),
      ).toBeNull();
    }
  });

  it('allows only validated public display fields into the server fallback', () => {
    expect(
      parseSavedAppearance({
        ...saved,
        deployment: { version: 'foreign-image' },
        agent_access: { allowed: true },
        secret: 'must-never-be-published',
      }),
    ).toEqual({ branding: saved.branding });
    expect(parseSavedAppearance({})).toBeNull();
    expect(
      parseSavedAppearance({
        ...saved,
        branding: { ...saved.branding, gatewayUrl: 'https://gateway.example.com' },
        features: { rag: true },
      }),
    ).toEqual({ branding: saved.branding });
  });

  it('uses saved branding while retaining only deployment metadata from the server', () => {
    const site = withDeployment(
      parseSavedAppearance({
        ...saved,
        branding: { ...saved.branding, orgUrl: '' },
        secret: 'must-never-be-published',
      }),
      {
        AGENT_WEB_APP_NAME: 'Old environment name',
        AGENT_WEB_ORG_URL: 'https://old.example.com',
        AGENT_DEPLOYMENT_SHA: 'image-version',
        AGENT_WEB_DEPLOYED_AT: '2026-10-10T12:00:00Z',
      },
    );
    expect(site.branding.appName).toBe('Admin configured app');
    expect(site.branding.orgUrl).toBe('');
    expect(site.deployment).toEqual({
      version: 'image-version',
      deployedAt: '2026-10-10T12:00:00.000Z',
    });
    expect(JSON.stringify(site)).not.toContain('must-never-be-published');
    expect(JSON.stringify(site)).not.toContain('Old environment name');
  });

  it.each([
    null,
    {},
    { ...saved, branding: {} },
    { ...saved, branding: { ...saved.branding, orgUrl: 'https://exa mple.com' } },
    { ...saved, branding: { ...saved.branding, statusUrl: 'https://%' } },
    { ...saved, branding: { ...saved.branding, appName: 42 } },
  ])(
    'returns safe display defaults for malformed saved settings without the environment branding',
    (value) => {
      const site = withDeployment(parseSavedAppearance(value), {
        AGENT_WEB_APP_NAME: 'Old environment branding',
        AGENT_WEB_ORG_URL: 'https://old.example.com',
        AGENT_DEPLOYMENT_SHA: 'image-version',
      });
      expect(site).toEqual({
        ...NEUTRAL_SITE_CONFIG,
        deployment: { version: 'image-version', deployedAt: '' },
      });
      expect(JSON.stringify(site)).not.toContain('Old environment branding');
      expect(JSON.stringify(site)).not.toContain('old.example.com');
    },
  );
});
