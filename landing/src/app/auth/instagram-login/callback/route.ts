import type { NextRequest } from "next/server";
import { relayBrowserAuth } from "@/lib/browser-auth";

export async function GET(request: NextRequest) {
  return relayBrowserAuth(request, "/auth/instagram-login/callback");
}
