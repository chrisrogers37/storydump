import { HardDrive, Instagram } from "lucide-react";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { PROVIDER_SETTINGS, type ConnectionProvider } from "@/lib/provider-settings";

const ICON = { instagram: Instagram, drive: HardDrive };

/**
 * A provider's card in a workspace being deleted: the accounts or folders by
 * name, and no controls. The deletion disconnects the workspace, and a
 * connection made meanwhile would go with it.
 */
export function EndingConnection({ provider, names }: { provider: ConnectionProvider; names: string[] }) {
  const { heading, id } = PROVIDER_SETTINGS[provider];
  const Icon = ICON[provider];
  return (
    <Card>
      <CardHeader>
        <h2 id={id} tabIndex={-1} className="page-title flex scroll-mt-6 items-center gap-2 text-lg leading-tight sm:text-xl">
          <Icon aria-hidden className="size-5 text-tap-ink" />{heading}
        </h2>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {names.map((name, index) => <p key={index} className="wrap-anywhere font-medium">{name}</p>)}
        <p className="text-muted-foreground">
          The deletion disconnects this workspace. After a restore, it can be connected here again.
        </p>
      </CardContent>
    </Card>
  );
}
