import Link from "next/link";
import type { ReactNode } from "react";
import { type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { NextStep } from "./being-deleted";

interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  description: string;
  /** More of the description, as its own paragraphs. */
  children?: ReactNode;
  action?: {
    label: string;
    href?: string;
    onClick?: () => void;
  };
}

export function EmptyState({ icon: Icon, title, description, children, action }: EmptyStateProps) {
  return (
    <div className="flex flex-col items-center justify-center py-12 text-center">
      <div className="flex h-12 w-12 items-center justify-center rounded-full bg-muted mb-4">
        <Icon className="h-6 w-6 text-muted-foreground" />
      </div>
      <h3 className="page-title text-lg">{title}</h3>
      <NextStep>
        <div className="text-sm text-muted-foreground mt-1 max-w-xs space-y-1">
          <p>{description}</p>
          {children}
        </div>
        {action && (
          <div className="mt-4">
            {action.href ? (
              <Button variant="outline" size="sm" asChild>
                <Link href={action.href}>{action.label}</Link>
              </Button>
            ) : (
              <Button variant="outline" size="sm" onClick={action.onClick}>
                {action.label}
              </Button>
            )}
          </div>
        )}
      </NextStep>
    </div>
  );
}
