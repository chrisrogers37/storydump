// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SubmitResult } from "@/lib/command-client";
import { workspaceEditorKey, type WorkspaceContext } from "@/lib/workspace-context";
import { SettingsEditorReads, SettingWriteStatus, useSettingDraft, useSettingsWrite } from "./editor-read-state";

const { refresh, session, send } = vi.hoisted(() => ({
  refresh: vi.fn(),
  session: vi.fn(),
  send: vi.fn<() => Promise<SubmitResult>>(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
vi.mock("@/lib/workspace-context-client", () => ({ readWorkspaceSession: session }));

const A: WorkspaceContext = { userId: "actor", workspaceId: "a", name: "Example A", role: "admin", state: "active" };
const B = { ...A, workspaceId: "b", name: "Example B" };
function verified(scope = A) {
  return {
    ok: true,
    data: { user: {
      userId: scope.userId, activeWorkspaceId: scope.workspaceId,
      workspaces: [{ id: scope.workspaceId, name: scope.name, role: scope.role, state: scope.state }],
    } },
  };
}

function Editor({ saved, name }: { saved: boolean | undefined; name: string | undefined }) {
  const publishing = useSettingsWrite("enable_instagram_api", saved);
  const draft = useSettingDraft(name, name);
  return (
    <>
      <button id="publish" disabled={publishing.blocked} onClick={() => void publishing.submit(!saved, send)}>
        {saved === undefined ? "Unknown" : saved ? "On" : "Off"}
      </button>
      <button id="dependent" disabled={publishing.blocked || saved !== true}>Change approval</button>
      <SettingWriteStatus write={publishing} />
      <button id="type" onClick={() => draft.edit("retained draft")}>Type a name</button>
      <button id="review" onClick={draft.reviewAgainst}>Keep my edits</button>
      <button id="reload" onClick={draft.reload}>Use saved name</button>
      <output>{draft.value}{draft.review ? " needs review" : ""}</output>
    </>
  );
}

let container: HTMLDivElement;
let root: Root;
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.resetAllMocks();
  session.mockResolvedValue(verified());
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

function draw(saved: boolean | undefined, revision: string, { scope = A, ready = true, name = "current name" } = {}) {
  act(() => root.render(
    <SettingsEditorReads key={workspaceEditorKey(scope)} scope={scope} revision={revision} ready={ready} fallback={<p>Settings unavailable</p>}>
      <Editor saved={saved} name={ready ? name : undefined} />
    </SettingsEditorReads>,
  ));
}
const button = (id: string) => container.querySelector<HTMLButtonElement>(`#${id}`)!;
async function click(id: string) {
  await act(async () => button(id).click());
}

describe("Settings saves use the verified workspace and a fresh read", () => {
  it("holds a pause before acknowledgment, then says accepted but unconfirmed until the saved value is read", async () => {
    const command = Promise.withResolvers<SubmitResult>();
    send.mockReturnValue(command.promise);
    draw(false, "r1");
    await click("publish");
    expect(button("publish").disabled).toBe(true);
    expect(refresh).not.toHaveBeenCalled();

    await act(async () => command.resolve({ ok: true, data: { outcome: "executed" } }));
    expect(container.textContent).toContain("accepted but the saved value isn’t confirmed");
    expect(button("publish").textContent).toBe("Off");
    expect(button("dependent").disabled).toBe(true);
    expect(session).toHaveBeenCalledOnce();
    expect(refresh).toHaveBeenCalledOnce();

    draw(true, "r2");
    expect(button("publish").textContent).toBe("On");
    expect(button("dependent").disabled).toBe(false);
    expect(container.textContent).toContain("Saved.");
    expect(send).toHaveBeenCalledOnce();
  });

  it.each([true, false])("holds a lost reply without inferring success from saved %s", async (savedAfter) => {
    send.mockResolvedValue({ ok: false, error: "unreachable", status: 0 });
    draw(false, "r1");
    await click("publish");
    await click("publish");
    expect(container.textContent).toContain("couldn’t confirm whether");
    expect(button("publish").disabled).toBe(true);

    draw(undefined, "r2", { ready: false });
    expect(button("publish").closest("[inert]")).not.toBeNull();
    draw(undefined, "r3");
    expect(button("publish").disabled).toBe(true);
    draw(savedAfter, "r4");
    expect(container.textContent).not.toContain("Saved.");
    expect(button("publish").disabled).toBe(false);
    expect(send).toHaveBeenCalledOnce();
  });

  it("refuses to start a reread if the session verification fails or reports a different selection", async () => {
    for (const response of [{ ok: false, status: 503 }, verified(B), verified({ ...A, role: "member" })]) {
      session.mockResolvedValue(response);
      send.mockResolvedValue({ ok: false, status: 503, error: "target_router_unreachable" });
      draw(false, "r1");
      await click("publish");
      expect(button("publish").disabled).toBe(true);
      expect(refresh).not.toHaveBeenCalled();
      const retry = Array.from(container.querySelectorAll("button")).find((el) => el.textContent === "Check saved value");
      expect(retry).toBeDefined();
      await act(async () => retry!.click());
      expect(refresh).not.toHaveBeenCalled();
    }
    expect(send).toHaveBeenCalledOnce();
  });

  it("discards a late reply on workspace switch and forwards zero follow-up reads from the old workspace", async () => {
    const command = Promise.withResolvers<SubmitResult>();
    send.mockReturnValue(command.promise);
    draw(false, "r1");
    await click("publish");
    draw(false, "r2", { scope: B });
    await act(async () => command.resolve({ ok: false, status: 503, error: "target_router_unreachable" }));
    expect(button("publish").disabled).toBe(false);
    expect(session).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
  });

  it("does not turn a definite refusal into a refresh or a held, unconfirmed result", async () => {
    send.mockResolvedValue({ ok: false, status: 403, error: "forbidden" });
    draw(false, "r1");
    await click("publish");
    expect(button("publish").disabled).toBe(false);
    expect(container.textContent).not.toContain("couldn’t confirm");
    expect(refresh).not.toHaveBeenCalled();
  });

  it("preserves a mounted draft across unavailable and changed reads until reviewed", async () => {
    draw(false, "r1");
    await click("type");
    draw(undefined, "r2", { ready: false });
    expect(container.querySelector("output")?.closest("[inert]")).not.toBeNull();
    draw(false, "r3", { name: "new saved name" });
    expect(container.querySelector("output")?.textContent).toBe("retained draft needs review");
    await click("review");
    expect(container.querySelector("output")?.textContent).toBe("retained draft");
    await click("reload");
    expect(container.querySelector("output")?.textContent).toBe("new saved name");
    expect(send).not.toHaveBeenCalled();
  });
});
