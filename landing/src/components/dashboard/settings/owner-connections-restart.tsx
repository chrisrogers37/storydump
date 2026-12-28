"use client";

import { useLayoutEffect, useState } from "react";
import { clearHandoff } from "./owner-connections-client";

/** A browser can carry the fragment across login and workspace redirects.
 * Drop it before the visitor continues. Never persist a request across sessions. */
export function OwnerConnectionRestart() {
  const [restart, setRestart] = useState(false);
  useLayoutEffect(() => {
    if (clearHandoff()) queueMicrotask(() => setRestart(true));
  }, []);
  return restart ? (
    <p role="status" className="text-sm">
      Connection request discarded. Sign in, choose a workspace and start again from your client.
    </p>
  ) : null;
}
