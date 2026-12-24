import { Young_Serif } from "next/font/google"

// The face of a wall's headline. It isn't in fonts.ts because the root layout
// would preload it on every page, and only the homepage and the sample have a
// wall. tokens.css maps it to the role font-headline.
export const wallFont = Young_Serif({
  variable: "--font-young-serif",
  subsets: ["latin"],
  weight: "400",
})
