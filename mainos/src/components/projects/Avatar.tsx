import { cn } from "@/lib/utils";
import { initials } from "@/lib/projects-data";

interface Props {
  name: string;
  role?: string;
  size?: "xs" | "sm" | "md";
  ring?: boolean;
  className?: string;
}

const sizes = {
  xs: "h-5 w-5 text-[9px]",
  sm: "h-6 w-6 text-[10px]",
  md: "h-8 w-8 text-[11px]",
};

const palette = [
  "bg-[image:var(--gradient-executive)]",
  "bg-chart-1/80",
  "bg-chart-2/80",
  "bg-chart-4/80",
  "bg-chart-3/80",
  "bg-chart-5/80",
  "bg-gold/80",
];

export function Avatar({ name, role, size = "sm", ring, className }: Props) {
  const displayName = name || "未知成员";
  const color = palette[(displayName.charCodeAt(0) || 0) % palette.length];
  return (
    <span
      title={role ? `${displayName} · ${role}` : displayName}
      className={cn(
        "inline-flex items-center justify-center rounded-full font-semibold text-white shrink-0",
        color,
        sizes[size],
        ring && "ring-2 ring-surface",
        className,
      )}
    >
      {initials(displayName)}
    </span>
  );
}

export function AvatarStack({
  names,
  max = 4,
  size = "sm",
}: {
  names: string[];
  max?: number;
  size?: "xs" | "sm" | "md";
}) {
  const shown = names.slice(0, max);
  const extra = names.length - shown.length;
  return (
    <div className="flex -space-x-1.5">
      {shown.map((name) => (
        <Avatar key={name} name={name} size={size} ring />
      ))}
      {extra > 0 && (
        <span
          className={cn(
            "inline-flex items-center justify-center rounded-full bg-muted text-muted-foreground font-semibold ring-2 ring-surface",
            size === "xs"
              ? "h-5 w-5 text-[9px]"
              : size === "md"
                ? "h-8 w-8 text-[11px]"
                : "h-6 w-6 text-[10px]",
          )}
        >
          +{extra}
        </span>
      )}
    </div>
  );
}
