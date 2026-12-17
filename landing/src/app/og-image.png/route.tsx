import { ImageResponse } from "next/og"
import type { NextRequest } from "next/server"
import { siteConfig } from "@/config/site"
import { BrandLettering, BrandMark } from "@/design/brand"
import { palette } from "@/design/palette"

export const runtime = "edge"

// The card is drawn with next/og's bundled font, so it fetches nothing from
// another origin.

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl
  // Capped so a hand-made URL can't overflow the card; the site's own
  // titles and subtitles fit well inside these.
  const title = (searchParams.get("title") || siteConfig.homeTitle).slice(0, 70)
  const subtitle = (
    searchParams.get("subtitle") || siteConfig.socialSubtitle
  ).slice(0, 110)

  return new ImageResponse(
    (
      <div
        style={{
          height: "100%",
          width: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          padding: "72px 80px",
          backgroundColor: palette.paper,
          color: palette.ink,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "9px" }}>
          <BrandMark width={60} height={60} fill={palette.tap} />
          <BrandLettering width={216} height={39} fill={palette.ink} style={{ marginTop: 5 }} />
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: "28px" }}>
          <div
            style={{
              display: "flex",
              fontSize: title.length > 40 ? "68px" : "84px",
              fontWeight: 800,
              letterSpacing: "-0.04em",
              lineHeight: 1,
              maxWidth: "1000px",
            }}
          >
            {title}
          </div>
          <div
            style={{
              display: "flex",
              fontSize: "30px",
              lineHeight: 1.35,
              color: "rgba(21, 19, 15, 0.75)",
              maxWidth: "940px",
            }}
          >
            {subtitle}
          </div>
        </div>
        <div style={{ display: "flex", height: "12px", width: "160px", borderRadius: "9999px", backgroundColor: palette.tap }} />
      </div>
    ),
    {
      width: 1200,
      height: 630,
    }
  )
}
