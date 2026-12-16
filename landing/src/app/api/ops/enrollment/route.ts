import { NextRequest, NextResponse } from "next/server";
import { enrollmentPolicy } from "@/lib/enrollment";
import {
  passThrough,
  readJsonObject,
  refuseCrossSite,
  requireSessionToken,
} from "@/lib/route-guards";
import { targetFetch } from "@/lib/target-api";

export async function POST(request: NextRequest) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;

  const token = await requireSessionToken();
  if (token instanceof NextResponse) return token;
  const body = await readJsonObject(request);
  if (body instanceof NextResponse) return body;
  const result = await targetFetch("/ops/enrollment", token, {
    method: "POST",
    body: JSON.stringify(body),
  });
  if (!result.ok) {
    if (result.status < 200 || result.status >= 300) return passThrough(result);
    return NextResponse.json({ error: "malformed_response" }, { status: 502 });
  }
  const policy = enrollmentPolicy(result.data);
  return policy
    ? NextResponse.json(policy, { headers: { "Cache-Control": "no-store" } })
    : NextResponse.json({ error: "malformed_response" }, { status: 502 });
}
