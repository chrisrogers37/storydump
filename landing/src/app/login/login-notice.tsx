"use client";

import { useEffect, useState } from "react";
import { takeSignOutReceipt } from "@/lib/signout-receipt";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Notice } from "@/components/ui/notice";
import { SIGNOUT_NOTICES, loginError, signoutNotice } from "./content";

function ConfirmedSignOut() {
  const [receipt, setReceipt] = useState<ReturnType<typeof takeSignOutReceipt>>();
  useEffect(() => {
    let current = true;
    queueMicrotask(() => {
      if (current) setReceipt(takeSignOutReceipt());
    });
    return () => { current = false; };
  }, []);
  // A reload or bookmarked URL carries no proof of either success or failure.
  if (!receipt) return null;
  const { revoked: sessions, revoked_tokens: tokens } = receipt;
  return (
    <Notice tone="success">
      {sessions} {sessions === 1 ? "session ended" : "sessions ended"}.{" "}
      {tokens === null
        ? "The server didn’t report how many personal API tokens were revoked."
        : <>{tokens} personal API {tokens === 1 ? "token" : "tokens"} revoked.</>}
    </Notice>
  );
}

/**
 * What a sign-out (`?signout=`) or a refusal
 * (`?error=`) says, above the sign-in button. A client component
 * so the page stays prerendered; the page wraps it in Suspense, as Next
 * requires of a static page that reads the query.
 */
export function LoginNotice() {
  const params = useSearchParams();
  const code = params.get("signout");
  if (code === "complete" && params.getAll("signout").length === 1) return <ConfirmedSignOut />;
  if (code?.startsWith("complete")) return <Notice>{SIGNOUT_NOTICES.incomplete}</Notice>;
  const signedOut = signoutNotice(code);
  if (signedOut) return <Notice>{signedOut}</Notice>;
  const copy = loginError(params.get("error"));
  if (!copy) return null;
  return (
    <Notice className="whitespace-pre-line">
      {copy.lead}
      <Link
        href={copy.href}
        className="font-medium underline underline-offset-4 hover:text-foreground"
      >
        {copy.link}
      </Link>
      {copy.tail}
    </Notice>
  );
}
