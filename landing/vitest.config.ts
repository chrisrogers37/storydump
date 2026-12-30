import { defineConfig } from "vitest/config";
import path from "path";

export default defineConfig({
  test: {
    // Node, not jsdom: everything under test here is server-side logic — the
    // OIDC state cookie, the origin gate, the tenant predicate. None of it
    // touches a DOM, and pulling one in would be a dependency for nothing.
    environment: "node",
    // {ts,tsx} — NOT "*.test.ts". The narrow pattern does not match .test.tsx,
    // and a test file that is never collected looks EXACTLY like one that
    // passes: green run, rc 0, nothing said. A test runner exists to end that
    // silence, so it must not live inside it. `src/lib/vitest-config.test.ts`
    // fails if this stops covering tsx.
    include: ["src/**/*.test.{ts,tsx}"],
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
      // It loads fonts only inside a Next.js build.
      "next/font/google": path.resolve(__dirname, "./src/design/wall-font.stub.ts"),
    },
  },
});
