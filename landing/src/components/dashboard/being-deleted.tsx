"use client";

import { createContext, useContext, type ReactNode } from "react";

/**
 * Whether the workspace on screen is being deleted. The page scope says so;
 * anywhere else it is false. A file of its own because `EmptyState` reads it,
 * and the public demo draws with that: it must not load the page scope's
 * session checks.
 */
export const BeingDeleted = createContext(false);

/** What an empty card advises. A workspace being deleted has nothing to begin, so there the title stands alone. */
export function NextStep({ children }: { children: ReactNode }) {
  return useContext(BeingDeleted) ? null : children;
}
