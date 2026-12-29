// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock("@/lib/api/adminSettings", () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AccountEntry } from "@/lib/api/accounts";
import { lookupAccounts } from "@/lib/api/accountLookup";
import { LocaleProvider } from "@/components/providers/LocaleProvider";
import { LOCALE_STORAGE_KEY } from "@/lib/i18n/locales";
import { loadDictionary } from "@/lib/i18n/translate";
import { listAdminTeams, type AdminTeamSummary } from "@/lib/api/adminTeams";
import { APIError } from "@/lib/utils/errors";

vi.mock("@/lib/api/adminTeams", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/adminTeams")>()),
  listAdminTeams: vi.fn(),
}));

import AdminTeamsPage from "./page";

function team(overrides: Partial<AdminTeamSummary> = {}): AdminTeamSummary {
  return {
    id: "ateam_1",
    name: "Platform",
    state: "active",
    owner: {
      user_id: "alice",
      display_name: "Alice Liddell",
      email: "alice@example.com",
      avatar_data_url: "data:image/svg+xml,<svg/>",
    },
    owner_standing: "active",
    member_count: 3,
    admin_count: 1,
    pending_request_count: 2,
    created_at: "2026-10-15T12:00:00Z",
    deleted_at: null,
    ...overrides,
  };
}

/** The account behind an owner, as the account lookup returns it. */
function account(
  id: string,
  name: string | null,
  email: string | null,
): AccountEntry {
  return {
    id,
    email,
    status: "active",
    identity: {
      email,
      login_name: null,
      phone: null,
      user_name: name,
      label: email ?? id,
    },
  } as AccountEntry;
}

const CAROL = "01M8KVSB4Q2N7X1C9D3F5G8W9Y";

beforeEach(() => {
  vi.mocked(listAdminTeams).mockReset();
  vi.mocked(lookupAccounts).mockResolvedValue({
    accounts: [
      account("alice", "Alice Liddell", "alice@example.com"),
      account("bob", null, "bob@example.com"),
      account(CAROL, null, null),
    ],
  });
  window.history.replaceState(null, "", "/admin/users/teams");
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Admin → Teams", () => {
  it("lists each team with its owner, counts and a link to it", async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [team()],
      next_before: null,
    });

    render(<AdminTeamsPage />);

    const link = await screen.findByRole("link", { name: "Platform" });
    expect(link).toHaveAttribute("href", "/admin/users/teams/ateam_1");
    // The member count opens the team's members in the People view.
    expect(
      screen.getByRole("link", { name: "3 members of Platform" }),
    ).toHaveAttribute("href", "/admin/users?team=ateam_1");
    const row = link.closest("tr")!;
    // The owner is named as every admin page names an account, linking to its page.
    expect(
      await within(within(row).getAllByRole("cell")[0]).findByRole("link", {
        name: "Alice Liddell alice@example.com",
      }),
    ).toHaveAttribute("href", "/admin/users/alice");
    expect(
      within(row)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(expect.arrayContaining(["3", "1", "2"]));
    expect(listAdminTeams).toHaveBeenCalledWith(
      { q: "", state: "active", before: null },
      expect.any(AbortSignal),
    );
    expect(screen.getByRole("link", { name: "Teams" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("names an owner without a profile name by the email, else as Unnamed user and the end of the id", async () => {
    const owner = team().owner;
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [
        // As the server sends it: the email stands in for the missing name.
        team({
          owner: {
            ...owner,
            user_id: "bob",
            display_name: "bob@example.com",
            email: "bob@example.com",
          },
        }),
        team({
          id: "ateam_2",
          name: "Data",
          owner: { ...owner, user_id: CAROL, display_name: "", email: null },
        }),
      ],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    const ownerCell = async (name: string) =>
      within(
        (await screen.findByRole("link", { name })).closest("tr")!,
      ).getAllByRole("cell")[0];
    expect(
      await within(await ownerCell("Platform")).findByRole("link", {
        name: "bob@example.com",
      }),
    ).toHaveAttribute("href", "/admin/users/bob");
    expect(
      await within(await ownerCell("Data")).findByRole("link", {
        name: "Unnamed user …5G8W9Y",
      }),
    ).toHaveAttribute("href", `/admin/users/${CAROL}`);
  });

  it("shows the name the team list has until the owner’s account is read", async () => {
    vi.mocked(lookupAccounts).mockReturnValue(new Promise(() => {}));
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [team()],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    const row = (await screen.findByRole("link", { name: "Platform" })).closest(
      "tr",
    )!;
    expect(within(row).getAllByRole("cell")[0]).toHaveTextContent(
      /^Alice Liddell alice$/,
    );
  });

  it("says beside the owner of an active team when the owner cannot use Agent", async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [
        team({ owner_standing: "suspended" }),
        team({
          id: "ateam_2",
          name: "Data",
          owner_standing: "access_withdrawn",
        }),
        // An owner whose account could not be read is not flagged.
        team({ id: "ateam_3", name: "Ops", owner_standing: null }),
        // A deleted team needs no owner.
        team({
          id: "ateam_4",
          name: "Old",
          state: "deleted",
          deleted_at: "2026-10-16T00:00:00Z",
          owner_standing: "deleted",
        }),
      ],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    const ownerCell = async (name: string) =>
      within(
        (await screen.findByRole("link", { name })).closest("tr")!,
      ).getAllByRole("cell")[0];

    // The standing is words with a dot; the hover text is on what holds both.
    expect(
      within(await ownerCell("Platform"))
        .getByText("Suspended")
        .closest("[title]"),
    ).toHaveAttribute(
      "title",
      "The owner cannot use Agent. Only the owner can appoint or remove admins, transfer ownership or delete the team.",
    );
    await within(await ownerCell("Data")).findByRole("link", {
      name: "Alice Liddell alice@example.com",
    });
    expect(await ownerCell("Data")).toHaveTextContent(
      /^Alice Liddell alice@example\.comAccess withdrawn$/,
    );
    expect(await ownerCell("Ops")).toHaveTextContent(
      /^Alice Liddell alice@example\.com$/,
    );
    expect(await ownerCell("Old")).toHaveTextContent(
      /^Alice Liddell alice@example\.com$/,
    );
  });

  it("names the member count of a team of one in the singular", async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [
        team({ member_count: 1 }),
        team({ id: "ateam_2", name: "Data", member_count: 0 }),
      ],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    expect(
      await screen.findByRole("link", { name: "1 member of Platform" }),
    ).toBeVisible();
    expect(
      screen.getByRole("link", { name: "0 members of Data" }),
    ).toBeVisible();
  });

  it("searches, filters by state and shows more", async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [team({ state: "deleted", deleted_at: "2026-10-16T00:00:00Z" })],
      next_before: "ateam_1",
    });
    render(<AdminTeamsPage />);
    await screen.findByText("Deleted", { selector: "th *" });

    fireEvent.change(screen.getByRole("searchbox", { name: "Search teams" }), {
      target: { value: "  bob  " },
    });
    fireEvent.keyDown(screen.getByRole("searchbox", { name: "Search teams" }), {
      key: "Enter",
    });
    await waitFor(() =>
      expect(listAdminTeams).toHaveBeenLastCalledWith(
        { q: "bob", state: "active", before: null },
        expect.any(AbortSignal),
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    await waitFor(() =>
      expect(listAdminTeams).toHaveBeenLastCalledWith(
        { q: "bob", state: "all", before: null },
        expect.any(AbortSignal),
      ),
    );
    // The next page starts after the last team shown, not after a row count.
    fireEvent.click(
      await screen.findByRole("button", { name: "Show more teams" }),
    );
    await waitFor(() =>
      expect(listAdminTeams).toHaveBeenLastCalledWith(
        { q: "bob", state: "all", before: "ateam_1" },
        expect.any(AbortSignal),
      ),
    );
    await waitFor(() =>
      expect(screen.getAllByRole("link", { name: "Platform" })).toHaveLength(2),
    );
  });

  it("keeps the search and the state shown in the address bar", async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [team()],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    await screen.findByRole("link", { name: "Platform" });

    fireEvent.change(screen.getByRole("searchbox", { name: "Search teams" }), {
      target: { value: "  bob  " },
    });
    fireEvent.keyDown(screen.getByRole("searchbox", { name: "Search teams" }), {
      key: "Enter",
    });
    fireEvent.click(screen.getByRole("button", { name: "Deleted" }));
    await waitFor(() =>
      expect(window.location.search).toBe("?q=bob&state=deleted"),
    );
  });

  it("opens with the search and state the address bar holds, as on Back from a team", async () => {
    window.history.replaceState(null, "", "/admin/users/teams?q=bob&state=all");
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [],
      next_before: null,
    });
    render(<AdminTeamsPage />);

    expect(await screen.findByText("No teams match")).toBeInTheDocument();
    expect(listAdminTeams).toHaveBeenCalledExactlyOnceWith(
      { q: "bob", state: "all", before: null },
      expect.any(AbortSignal),
    );
    expect(screen.getByRole("searchbox", { name: "Search teams" })).toHaveValue(
      "bob",
    );
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("names the filter that found nothing", async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    expect(await screen.findByText("No active teams")).toBeInTheDocument();

    // Active teams may well exist; none of them is deleted.
    fireEvent.click(screen.getByRole("button", { name: "Deleted" }));
    expect(await screen.findByText("No deleted teams")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search teams" }), {
      target: { value: "bob" },
    });
    fireEvent.keyDown(screen.getByRole("searchbox", { name: "Search teams" }), {
      key: "Enter",
    });
    expect(
      await screen.findByText("No deleted teams match"),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "All" }));
    expect(await screen.findByText("No teams match")).toBeInTheDocument();

    // The way back from a search that found nothing keeps the state shown.
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByText("No teams yet")).toBeInTheDocument();
  });

  it("keeps the rows when Refresh fails, and says from when they are", async () => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 11, 20, 9, 12) });
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [team()],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    await screen.findByRole("link", { name: "Platform" });
    vi.setSystemTime(new Date(2026, 11, 20, 9, 30));
    vi.mocked(listAdminTeams).mockRejectedValueOnce(new Error("Out of reach"));
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(
      await screen.findByText("Could not refresh. Showing 09:12."),
    ).toBeInTheDocument();
    expect(screen.getByText("Out of reach")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Platform" })).toBeInTheDocument();
  });

  it("is in the administrator’s language", async () => {
    await loadDictionary("zh-CN");
    localStorage.setItem(LOCALE_STORAGE_KEY, "zh-CN");
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [team({ owner_standing: "access_withdrawn" })],
      next_before: "ateam_1",
    });
    render(
      <LocaleProvider>
        <AdminTeamsPage />
      </LocaleProvider>,
    );
    expect(
      await screen.findByRole("link", { name: "Platform 的 3 名成员" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("已撤销权限").length).toBeGreaterThan(0);
    expect(
      screen.getByRole("button", { name: "显示更多有效的团队" }),
    ).toBeInTheDocument();
    localStorage.clear();
  });

  it("shows the admin notice when access is refused", async () => {
    vi.mocked(listAdminTeams).mockRejectedValue(
      new APIError("forbidden", "Forbidden", 403),
    );
    render(<AdminTeamsPage />);
    expect(
      await screen.findByText("Admin access required"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});
