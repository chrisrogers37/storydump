import type { NextRequest } from "next/server";
import { relayBrowserAuth } from "@/lib/browser-auth";
import { refuseCrossSite } from "@/lib/route-guards";

export async function POST(request: NextRequest) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;
  return relayBrowserAuth(request, "/auth/google/mailbox");
}
