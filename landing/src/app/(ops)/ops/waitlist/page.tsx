import { Fragment } from "react";
import { notFound } from "next/navigation";
import { EnrollmentControls } from "@/components/ops/enrollment-controls";
import { AdmitAddress, WaitlistAction } from "@/components/ops/waitlist-actions";
import { Card } from "@/components/ui/card";
import { Notice } from "@/components/ui/notice";
import { PageHeader } from "@/design/page-header";
import {
  countLine,
  joinedLabel,
  stateDetail,
  STATE_LABELS,
  WAITLIST_COPY,
  waitlistRows,
} from "@/lib/ops-waitlist";
import { enrollmentPolicy } from "@/lib/enrollment";
import { getSessionToken } from "@/lib/session";
import { targetFetch } from "@/lib/target-api";

export const metadata = { title: "Waitlist" };

/** The API's refusals that make this page the site's 404. */
const REFUSED = new Set([401, 403, 404]);

/** A row's line, a dot after each part but the last. It breaks between parts, never inside one. */
function Line({ parts }: { parts: readonly string[] }) {
  return parts.map((part, i) => (
    <Fragment key={part}>
      {i > 0 && " "}
      <span className="whitespace-nowrap">{i < parts.length - 1 ? `${part} ·` : part}</span>
    </Fragment>
  ));
}

/**
 * The waitlist and every admission made off it, newest first (#1723), each
 * with where it stands: waiting → Admit; admitted or emailed → Send again;
 * signed up → nothing. Beside the state, since when an address is let in and
 * when its link ends; over the table, how many are let in and haven't signed
 * up. Above it, a field admits any address.
 *
 * ── Its own refusal is what holds ──────────────────────────────────────────
 *
 * Next renders the layout and this page in parallel, so the layout's 404 for
 * someone who is not an operator does not stop this read. The read is the
 * API's to refuse (`require_ops`), and its 401, 403 or 404 is this page's
 * 404, the same one the layout gives.
 *
 * A read that fails otherwise says so. It is never shown as an empty list,
 * which would tell the owner that no one is waiting.
 */
export default async function OpsWaitlistPage() {
  const token = await getSessionToken();
  if (!token) notFound();
  const result = await targetFetch("/ops/waitlist", token);
  if (!result.ok && REFUSED.has(result.status)) notFound();
  const rows = result.ok ? waitlistRows(result.data) : null;
  const intake = await targetFetch("/ops/enrollment", token);
  const policy = intake.ok ? enrollmentPolicy(intake.data) : null;
  const freshDisabled = !policy?.can_admit;
  const expectedRevision = policy?.mode === "managed" ? policy.revision : undefined;
  const now = new Date();

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <PageHeader title={WAITLIST_COPY.title} description={WAITLIST_COPY.description} />

      <Card className="p-4">
        <EnrollmentControls key={policy?.revision} policy={policy} />
      </Card>

      <Card className="p-4">
        <AdmitAddress disabled={freshDisabled} expectedRevision={expectedRevision} />
      </Card>

      {rows === null ? (
        <Notice tone="error">{WAITLIST_COPY.unreadable}</Notice>
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{WAITLIST_COPY.empty}</p>
      ) : (
        <section aria-labelledby="waitlist-rows" className="space-y-2">
          <h2 id="waitlist-rows" className="text-sm font-semibold">
            {countLine(rows)}
          </h2>
          <p className="text-xs text-muted-foreground">{WAITLIST_COPY.clock}</p>
          <div className="overflow-x-auto rounded-xl border bg-card">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b text-left text-xs text-muted-foreground">
                  <th scope="col" className="px-4 py-2 font-medium">
                    Address
                  </th>
                  <th scope="col" className="hidden px-4 py-2 font-medium sm:table-cell">
                    Joined
                  </th>
                  <th scope="col" className="hidden px-4 py-2 font-medium sm:table-cell">
                    State
                  </th>
                  <th scope="col" className="px-4 py-2">
                    <span className="sr-only">Action</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const stateLabel = STATE_LABELS[row.state];
                  const detail = stateDetail(row, now);
                  const joined = joinedLabel(row);
                  return (
                    <tr key={row.email} className="border-b align-top last:border-b-0">
                      <td className="px-4 py-3">
                        <span className="font-medium [overflow-wrap:anywhere]">{row.email}</span>
                        {/* A phone has room for the address and its action: the
                            two columns beside them fold into one line under it. */}
                        <span className="mt-0.5 block text-xs text-muted-foreground sm:hidden">
                          <Line parts={[stateLabel, ...detail, row.joinedAt === null ? joined : `joined ${joined}`]} />
                        </span>
                      </td>
                      <td className="hidden px-4 py-3 whitespace-nowrap text-muted-foreground sm:table-cell">
                        {joined}
                      </td>
                      <td className="hidden px-4 py-3 sm:table-cell">
                        {stateLabel}
                        {detail.length > 0 && (
                          <span className="block text-xs text-muted-foreground">
                            <Line parts={detail} />
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <WaitlistAction email={row.email} state={row.state} freshDisabled={freshDisabled} expectedRevision={expectedRevision} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
