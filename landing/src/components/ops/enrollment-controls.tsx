"use client";

import { useRef, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { enrollmentPolicy, postEnrollment, type EnrollmentPolicy } from "@/lib/enrollment";
import { formatInZone } from "@/lib/zoned-dates";

const ACTION_LABELS = {
  pause: "Pause new admissions",
  open: "Open a new wave",
  resume: "Resume this wave",
} as const;

const REASON_LABELS = {
  operator_decision: "Operator decision",
  capacity: "Capacity",
  incident: "Incident",
  planned_review: "Planned review",
} as const;

const MODE_LABELS = {
  compatibility: "Early access",
  paused: "New admissions paused",
  managed: "Managed intake",
} as const;

function formatTime(value: string) {
  return formatInZone(value, "UTC", { dateStyle: "medium", timeStyle: "short" });
}

export function EnrollmentControls({ policy }: { policy: EnrollmentPolicy | null }) {
  const router = useRouter();
  const [action, setAction] = useState(policy?.actions[0] ?? "pause");
  const [pending, setPending] = useState(false);
  const [line, setLine] = useState("");
  const attempt = useRef<{ payload: string; key: string } | null>(null);
  const inFlight = useRef(false);

  if (!policy) {
    return <p role="status">Intake status is unavailable. Reload to confirm it before issuing new admissions.</p>;
  }
  const revision = policy.revision;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    if (inFlight.current || !form.has("confirm")) return;
    const cutoff = form.get("cutoff");
    const fields = {
      action,
      reason: form.get("reason"),
      expected_revision: revision,
      ...(action === "open" ? {
        wave: form.get("wave"),
        limit: Number(form.get("limit")),
        closes_at: typeof cutoff === "string" && cutoff ? new Date(cutoff).toISOString() : null,
      } : {}),
    };
    const payload = JSON.stringify(fields);
    if (attempt.current?.payload !== payload) {
      attempt.current = { payload, key: crypto.randomUUID() };
    }
    inFlight.current = true;
    setPending(true);
    setLine("");
    try {
      const result = await postEnrollment({ ...fields, request_key: attempt.current.key });
      if (result.ok && enrollmentPolicy(result.data)) {
        setLine("Intake policy saved.");
        router.refresh();
      } else if (!result.ok && result.status === 409) {
        setLine("That change is no longer available. Review the current policy and confirm again.");
        router.refresh();
      } else if (!result.ok && result.status === 403) {
        setLine("You’re no longer authorized for that change.");
        router.refresh();
      } else if (!result.ok && result.status === 400) {
        setLine("Check the wave details and try again.");
      } else {
        setLine("We couldn’t confirm the change. Retry with the same details or reload the policy.");
      }
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }

  return (
    <section aria-labelledby="intake-policy" className="space-y-3">
      <h2 id="intake-policy" className="text-sm font-semibold">Intake policy</h2>
      <p className="text-sm">
        {MODE_LABELS[policy.mode]} · Revision {policy.revision} · Effective {formatTime(policy.effective_at)} UTC
      </p>
      {policy.wave && (
        <p className="text-sm">
          Wave {policy.wave} · {policy.remaining} of {policy.limit} spots remaining
          {policy.closes_at && <> · Closes {formatTime(policy.closes_at)} UTC</>}
        </p>
      )}
      {policy.reason && (
        <p className="text-sm">Last reason: {REASON_LABELS[policy.reason as keyof typeof REASON_LABELS]}</p>
      )}
      {policy.admission_state === "full" && <p className="text-sm">This wave is full or closed.</p>}
      <p className="text-sm text-muted-foreground">
        Pausing stops new admissions. Existing sign-ins, invitations and issued links remain available.
      </p>
      {policy.actions.length > 0 && (
        <form onSubmit={submit} className="space-y-3">
          <fieldset disabled={pending} className="space-y-3">
            <label className="block text-sm">
              Action{" "}
              <select value={action} onChange={(event) => setAction(event.target.value as typeof action)}>
                {policy.actions.map((option) => <option key={option} value={option}>{ACTION_LABELS[option]}</option>)}
              </select>
            </label>
            {action === "open" && (
              <>
                <label className="block text-sm">
                  Wave name
                  <Input name="wave" required maxLength={48} pattern="[a-z0-9][a-z0-9\-]{0,47}" />
                </label>
                <label className="block text-sm">
                  New admission limit
                  <Input name="limit" required type="number" min={1} max={2147483647} step={1} />
                </label>
                <label className="block text-sm">
                  Close time (optional, your local time)
                  <Input name="cutoff" type="datetime-local" />
                </label>
              </>
            )}
            <label className="block text-sm">
              Reason{" "}
              <select name="reason" required defaultValue="">
                <option value="" disabled>Choose a reason</option>
                {Object.entries(REASON_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label className="block text-sm">
              <input key={action} type="checkbox" name="confirm" required /> Confirm this change
            </label>
            <Button type="submit" size="sm">{pending ? "Saving…" : ACTION_LABELS[action]}</Button>
          </fieldset>
        </form>
      )}
      {line && <p role="status" className="text-sm">{line}</p>}
    </section>
  );
}
