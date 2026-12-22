// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SidebarBrand } from './SidebarBrand';

const branding = { appName: 'Example Agent', orgName: '', orgUrl: '', statusUrl: '' };

vi.mock('@/components/providers', () => ({ useT: () => (key: string) => key }));
vi.mock('@/components/providers/SiteConfigProvider', () => ({
  useSiteConfig: () => ({ branding }),
}));

describe('SidebarBrand', () => {
  afterEach(cleanup);

  beforeEach(() => {
    branding.orgName = '';
    branding.orgUrl = '';
  });

  it('shows the organisation under the product name, linking out in a new tab', () => {
    branding.orgName = 'Example University · Systems Lab';
    branding.orgUrl = 'https://lab.example.edu/';
    render(<SidebarBrand action={<button type="button">Toggle</button>} />);

    // One link for the product by name; the mark's copy is hidden from it.
    expect(screen.getByRole('link', { name: 'Example Agent' })).toHaveAttribute('href', '/');
    const org = screen.getByRole('link', { name: 'Example University · Systems Lab' });
    expect(org).toHaveAttribute('href', 'https://lab.example.edu/');
    expect(org).toHaveAttribute('target', '_blank');
    expect(org).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getAllByRole('link')).toHaveLength(2);
  });

  it('names the organisation without a link when it has no address', () => {
    branding.orgName = 'Example University · Systems Lab';
    render(<SidebarBrand action={<button type="button">Toggle</button>} />);
    expect(screen.getByText('Example University · Systems Lab')).toBeInTheDocument();
    expect(screen.getAllByRole('link')).toHaveLength(1);
  });

  it('shows the product name alone when no organisation is configured', () => {
    render(<SidebarBrand action={<button type="button">Toggle</button>} />);
    expect(screen.getAllByRole('link')).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Example Agent' })).toHaveAttribute('href', '/');
  });
});
