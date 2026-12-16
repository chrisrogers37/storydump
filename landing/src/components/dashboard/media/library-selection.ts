import { createContext } from "react";

/** Recheck the selected workspace before dispatch and after settling
 * deferred Library reads. The API remains responsible for access. */
export const LibrarySelection = createContext<() => boolean>(() => false);
