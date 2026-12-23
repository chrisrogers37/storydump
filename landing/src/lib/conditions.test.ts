/**
 * The condition surface's derivation: which facts the database already holds
 * become a line on the overview, in which words, pointing where.
 *
 * The words are asserted against the tabs' own vocabularies
 * (`destinationStateBadge`, `destinationConnectionCaption`, `sourceStateLabel`,
 * `sourceFolderName`) rather than retyped, because the property is that the panel and the tab say the same
 * thing about the same row — a person told "Reconnect needed" here must find
 * "Reconnect needed" when they follow the link.
 */

import { describe, expect, it } from "vitest";
import {
  ALL_CLEAR_DETAIL,
  RESOLVED_IN,
  deriveConditions,
  nextSetupStep,
  type ConditionInputs,
} from "./conditions";
import {
  destinationConnectionCaption,
  destinationStateBadge,
} from "./destination";
import { sourceFolderName, sourceStateLabel } from "./drive";

type AccountInput = ConditionInputs["accounts"][number];
type SourceInput = ConditionInputs["sources"][number];

function account(over: Partial<AccountInput> = {}): AccountInput {
  return {
    id: "acc-1",
    handle: "storyco",
    display_name: null,
    state: "active",
    credential_status: "active",
    ...over,
  };
}

function source(over: Partial<SourceInput> = {}): SourceInput {
  return { id: "src-1", provider: "gdrive", state: "active", folder_name: "Summer", ...over };
}

const NOTHING: ConditionInputs = { accounts: [], sources: [], intentsByState: {} };

describe("deriveConditions — a healthy workspace", () => {
  it("has no conditions when every destination, folder and post is in order", () => {
    expect(
      deriveConditions({
        accounts: [account()],
        sources: [source()],
        intentsByState: { scheduled: 4, awaiting_approval: 2, posted: 10 },
      }),
    ).toEqual([]);
  });

  it("has no conditions when there is nothing yet — an empty workspace is not a fault", () => {
    expect(deriveConditions(NOTHING)).toEqual([]);
  });
});

describe("deriveConditions — destinations (Accounts)", () => {
  it("names a destination that needs reconnecting and sends the person to Accounts", () => {
    expect(
      deriveConditions({ ...NOTHING, accounts: [account({ state: "reauth_required" })] }),
    ).toEqual([
      {
        key: "account:acc-1",
        text: "storyco — Reconnect needed",
        ...RESOLVED_IN.accounts,
      },
    ]);
  });

  it.each(["reauth_required", "moved", "a-state-this-build-does-not-know"])(
    "a destination in state %s is a condition, in its badge's own words",
    (state) => {
      const [line] = deriveConditions({ ...NOTHING, accounts: [account({ state })] });
      expect(line.text).toBe(`storyco — ${destinationStateBadge(state).label}`);
      expect(line.href).toBe(RESOLVED_IN.accounts.href);
    },
  );

  it.each(["expired", "revoked"] as const)(
    "an active destination whose Instagram access is %s is a condition, as the Accounts tab says",
    (credential_status) => {
      const [line] = deriveConditions({
        ...NOTHING,
        accounts: [account({ credential_status })],
      });
      expect(line.text).toBe(`storyco — ${destinationConnectionCaption(credential_status)}`);
      expect(line.href).toBe(RESOLVED_IN.accounts.href);
    },
  );

  it("a destination posted to by hand (never connected to Instagram) is not a condition", () => {
    expect(
      deriveConditions({ ...NOTHING, accounts: [account({ credential_status: "none" })] }),
    ).toEqual([]);
  });

  it("a destination wrong in both ways is ONE line, and its state is the reason given", () => {
    const lines = deriveConditions({
      ...NOTHING,
      accounts: [account({ state: "reauth_required", credential_status: "revoked" })],
    });
    expect(lines).toHaveLength(1);
    expect(lines[0].text).toBe("storyco — Reconnect needed");
  });

  it("names the destination the way its Accounts row is titled", () => {
    const [line] = deriveConditions({
      ...NOTHING,
      accounts: [account({ display_name: "Story Co", state: "reauth_required" })],
    });
    expect(line.text).toBe("Story Co — Reconnect needed");
  });
});

describe("deriveConditions — folders (Integrations)", () => {
  it("names a folder whose sync failed and sends the person to Integrations", () => {
    expect(deriveConditions({ ...NOTHING, sources: [source({ state: "error" })] })).toEqual([
      {
        key: "source:src-1",
        text: `Summer — ${sourceStateLabel("error")}`,
        ...RESOLVED_IN.integrations,
      },
    ]);
  });

  it("a folder the picker never named reads as the Drive card reads it", () => {
    const [line] = deriveConditions({
      ...NOTHING,
      sources: [source({ state: "error", folder_name: null })],
    });
    expect(line.text).toBe(
      `${sourceFolderName({ folder_name: null })} — ${sourceStateLabel("error")}`,
    );
  });

  it("a paused folder — removed, or its grant disconnected — is a decision, not a condition", () => {
    expect(deriveConditions({ ...NOTHING, sources: [source({ state: "paused" })] })).toEqual([]);
  });

  it("past posts are not a folder: only Drive is named here", () => {
    const pastPosts = source({ provider: "instagram_past_posts", state: "error" });
    expect(deriveConditions({ ...NOTHING, sources: [pastPosts] })).toEqual([]);
  });
});

describe("deriveConditions — posts (Queue)", () => {
  it.each([
    [1, "1 post needs attention"],
    [3, "3 posts need attention"],
  ])("%i review_required post(s) read as %j and send the person to the Queue", (n, text) => {
    expect(
      deriveConditions({ ...NOTHING, intentsByState: { review_required: n } }),
    ).toEqual([{ key: "review_required", text, ...RESOLVED_IN.queue }]);
  });

  it("only review_required is a decision the workspace owes — the rest is the Queue's ordinary work", () => {
    expect(
      deriveConditions({
        ...NOTHING,
        intentsByState: {
          review_required: 0,
          awaiting_approval: 5,
          publishing_ambiguous: 1,
          failed: 2,
        },
      }),
    ).toEqual([]);
  });
});

describe("deriveConditions — the panel as a whole", () => {
  it("lists destinations, then folders, then posts, one line each with a distinct key", () => {
    const lines = deriveConditions({
      accounts: [
        account({ id: "a1", state: "reauth_required" }),
        account({ id: "a2" }),
        account({ id: "a3", handle: "other", credential_status: "expired" }),
      ],
      sources: [source({ id: "s1", state: "error" }), source({ id: "s2" })],
      intentsByState: { review_required: 2 },
    });
    expect(lines.map((l) => l.key)).toEqual([
      "account:a1",
      "account:a3",
      "source:s1",
      "review_required",
    ]);
  });

  it("the all-clear sentence names every kind of condition checked, so it claims no more than was looked at", () => {
    // One clause per kind `deriveConditions` reads. A new kind is a new clause.
    expect(ALL_CLEAR_DETAIL).toMatch(/account/);
    expect(ALL_CLEAR_DETAIL).toMatch(/folder/);
    expect(ALL_CLEAR_DETAIL).toMatch(/post/);
  });

  it("the all-clear's post clause is the review condition's own words, never that no post is waiting", () => {
    // A post waiting for a tap is the Queue's ordinary work, so the all-clear
    // stands beside a Queue of them; "no post is waiting on a decision" read as
    // a contradiction of it (#1649).
    const [review] = deriveConditions({ ...NOTHING, intentsByState: { review_required: 1 } });
    expect(review.text).toMatch(/needs attention$/);
    expect(ALL_CLEAR_DETAIL).toMatch(/no post needs attention\.$/);
    expect(ALL_CLEAR_DETAIL).not.toMatch(/waiting/);
  });
});

describe("nextSetupStep — what an unset workspace is pointed at instead of an all-clear", () => {
  const ACCOUNT = { id: "a1" };
  const FOLDER = { removed: false };

  it("no Instagram account: step 1, on the Accounts tab", () => {
    const step = nextSetupStep({ accounts: [], sources: [FOLDER] });
    expect(step).toMatchObject({
      number: 1,
      title: "Connect your Instagram account to get started",
      ...RESOLVED_IN.accounts,
    });
  });

  it("an account but no folder: step 2, on the Integrations tab", () => {
    const step = nextSetupStep({ accounts: [ACCOUNT], sources: [] });
    expect(step).toMatchObject({
      number: 2,
      title: "Connect Google Drive and pick a folder",
      ...RESOLVED_IN.integrations,
    });
  });

  it("a removed folder is not a connected one", () => {
    expect(
      nextSetupStep({ accounts: [ACCOUNT], sources: [{ removed: true }] })?.number,
    ).toBe(2);
  });

  it("a member is told an admin connects it, with no button", () => {
    expect(nextSetupStep({ accounts: [], sources: [] }, { isAdmin: false })).toEqual({
      number: 1,
      title: "Waiting on an admin to connect Instagram",
      detail: "That's the account your Stories will be posted to.",
    });
    expect(nextSetupStep({ accounts: [ACCOUNT], sources: [] }, { isAdmin: false })).toEqual({
      number: 2,
      title: "Waiting on an admin to connect Google Drive",
      detail: "Storydump picks each Story from the photos and videos in the folders an admin connects.",
    });
  });

  it("an account and a connected folder: set up, nothing to point at", () => {
    expect(
      nextSetupStep({ accounts: [ACCOUNT], sources: [{ removed: true }, FOLDER] }),
    ).toBeNull();
  });
});
