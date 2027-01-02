"use client";

import { useEffect, useState } from "react";

// Matches workspaces.source_code. This label never selects a source for a change.
export function SourceCode({ id }: { id: string }) {
  const [label, setLabel] = useState<{ id: string; code: string }>();
  useEffect(() => {
    if (!globalThis.crypto?.subtle) return;
    let current = true;
    const bytes = new TextEncoder().encode("storydump.source:" + id);
    void crypto.subtle.digest("SHA-256", bytes).then(hash => {
      const code = Array.from(new Uint8Array(hash, 0, 4), byte => byte.toString(16).padStart(2, "0")).join("");
      if (current) setLabel({ id, code });
    }).catch(() => { /* Keep Settings usable if the browser blocks Web Crypto. */ });
    return () => { current = false; };
  }, [id]);
  return label?.id === id ? <span className="whitespace-nowrap"> · Source <code>{label.code}</code></span> : null;
}
