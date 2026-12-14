import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

type AlertVariant = "error" | "success" | "info";

const ALERT_CLASSES: Record<AlertVariant, string> = {
  error: "border-red-500/40 bg-red-500/10 text-red-200",
  success: "border-emerald-500/40 bg-emerald-500/10 text-emerald-200",
  info: "border-blue-500/40 bg-blue-500/10 text-blue-200",
};

export function Alert({
  variant = "info",
  children,
  className,
}: {
  variant?: AlertVariant;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      role={variant === "error" ? "alert" : "status"}
      className={cn("rounded-lg border px-3.5 py-2.5 text-sm", ALERT_CLASSES[variant], className)}
    >
      {children}
    </div>
  );
}
