import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { Destination } from "@/lib/types";
import type { WorkspaceContext } from "@/lib/workspace-context";
import { AccountConnectionScope, AccountsTab } from "./accounts-tab";
import { SettingsEditorReads } from "./editor-read-state";
import { TelegramCard } from "./telegram-card";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));

const context: WorkspaceContext = {
  workspaceId: "workspace", userId: "person", name: "Example", state: "active", role: "admin",
};
const destination: Destination = {
  id: "account", provider_account_ref: "sample", handle: "sample", display_name: "Example",
  state: "reauth_required", next_slot_at: null, last_posted_at: null, credential_status: "expired",
  credential_connected_at: null, tz: null,
};

function accounts(isAdmin: boolean) {
  return renderToStaticMarkup(
    <SettingsEditorReads scope={{ ...context, role: isAdmin ? "admin" : "member" }} revision="read" ready fallback={null}>
      <AccountConnectionScope workspaceId={context.workspaceId}>
        <AccountsTab accounts={[destination]} workspaceId={context.workspaceId} isAdmin={isAdmin} />
      </AccountConnectionScope>
    </SettingsEditorReads>,
  );
}

function telegram(isAdmin: boolean, linked: boolean, bindingsKnown = true) {
  return renderToStaticMarkup(
    <SettingsEditorReads scope={{ ...context, role: isAdmin ? "admin" : "member" }} revision="read" ready fallback={null}>
      <TelegramCard workspaceId={context.workspaceId} telegramLinked={linked}
        telegramDisplayName={null} bindings={bindingsKnown ? [] : null}
        canRemoveGroups={isAdmin} onError={vi.fn()} onNotice={vi.fn()} />
    </SettingsEditorReads>,
  );
}

describe("positive roles in Settings", () => {
  it("keeps the destination readable and withholds account management for members", () => {
    expect(accounts(false)).toContain("Example");
    expect(accounts(false)).not.toContain(">Remove<");
    expect(accounts(false)).not.toContain(">Connect Instagram<");
    expect(accounts(true)).toContain(">Remove<");
    expect(accounts(true)).toContain(">Connect Instagram<");
  });

  it("keeps personal Telegram unlink and requires an admin, identity and readable bindings for a group start", () => {
    const member = telegram(false, true);
    expect(member).toContain(">Unlink<");
    expect(member).not.toContain(">Add a Telegram group<");
    expect(telegram(true, false)).not.toContain(">Add a Telegram group<");
    expect(telegram(true, true, false)).not.toContain(">Add a Telegram group<");
    expect(telegram(true, true)).toContain(">Add a Telegram group<");
  });
});
