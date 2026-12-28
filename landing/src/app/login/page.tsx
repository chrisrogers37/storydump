import { Suspense } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { GoogleLoginButton } from "@/components/auth/google-login-button";
import { OwnerConnectionRestart } from "@/components/dashboard/settings/owner-connections-restart";
import { siteConfig } from "@/config/site";
import { noindexMetadata } from "@/lib/seo";
import { Wordmark } from "@/design/brand";
import { Screen } from "@/design/screen";
import { PageHeader } from "@/design/page-header";
import { Card } from "@/components/ui/card";
import { buttonVariants } from "@/components/ui/button";
import { NEW_HERE, WAITLIST_HREF } from "./content";
import { LoginNotice } from "./login-notice";

export const metadata = {
  title: "Sign in",
  description: `Sign in to ${siteConfig.name} with Google.`,
  ...noindexMetadata,
};

/**
 * Sign in. One way in.
 *
 * There is no Telegram login widget, hidden or otherwise. Such a widget signs
 * a credential with the bot token, which would make the whole tier
 * Telegram-rooted, and a second option would keep that root alive underneath
 * a new button. There is no configuration of this page that adds it.
 *
 * Telegram is in the product — it is a channel you bind to a workspace, and an
 * identity you can link once signed in. It is not a way to bootstrap an
 * account, because an account is a `users` row that has no Telegram column to
 * bootstrap from.
 *
 * ONE CONTROL, DELIBERATELY. There is nothing to compare and nothing to choose
 * between, so the card holds a single full-width button, no separator, no "or",
 * and no second-choice styling. A chooser with one option is a chooser that
 * teaches the reader to look for the other one.
 *
 * The card cannot be empty, so nothing guards for that: the button is an
 * unconditional link to the web sign-in relay rather than something that
 * renders null when this tier cannot see Google's credentials. See
 * GoogleLoginButton for why that question is the API's.
 */
export default function LoginPage() {
  return (
    <Screen>
      <Link
        href="/"
        className="inline-flex items-center gap-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Back to {siteConfig.name}
      </Link>

      <PageHeader
        align="center"
        title={<Wordmark className="justify-center" markClassName="size-7" />}
        description="Sign in to your Story queue."
      />

      <OwnerConnectionRestart />
      <Suspense fallback={null}>
        <LoginNotice />
      </Suspense>

      <Card className="gap-3 p-6">
        <GoogleLoginButton />
        <p className="text-center text-sm text-muted-foreground">
          If you opened a saved Storydump page, sign in and choose its workspace before reopening it.
        </p>
      </Card>

      <div className="flex flex-col items-center gap-3">
        <p className="text-center text-xs text-muted-foreground">{NEW_HERE.line}</p>
        <Link href={WAITLIST_HREF} className={buttonVariants({ variant: "outline", size: "xl" })}>
          {NEW_HERE.button}
        </Link>
      </div>
    </Screen>
  );
}
