import { useId, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";

const sections = [
  ["classification", "分类与标签"],
  ["access", "访问权限"],
  ["policy", "AI处理策略"],
  ["relations", "文档关联"],
] as const;

type SectionId = (typeof sections)[number][0];

export function ReaderToolbar({
  panels,
}: {
  panels: Record<SectionId, { summary: string; content: ReactNode }>;
}) {
  const id = useId();
  const [expanded, setExpanded] = useState<SectionId | null>(null);

  return (
    <div className="mt-4 rounded-lg border border-border bg-surface/60">
      <div className="flex flex-wrap gap-px" aria-label="文档设置">
        {sections.map(([section, label]) => (
          <button
            key={section}
            id={`${id}-${section}-trigger`}
            type="button"
            aria-expanded={expanded === section}
            aria-controls={`${id}-${section}-panel`}
            onClick={() => setExpanded((current) => (current === section ? null : section))}
            className="flex min-w-[140px] flex-1 items-center gap-2 rounded-md px-3 py-2 text-left transition hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30"
          >
            <span className="min-w-0 flex-1">
              <span className="block text-[11.5px] font-medium text-foreground">{label}</span>
              <span
                className="block truncate text-[10.5px] text-muted-foreground"
                title={panels[section].summary}
              >
                {panels[section].summary}
              </span>
            </span>
            <ChevronDown
              className={`h-3 w-3 shrink-0 text-muted-foreground transition-transform ${expanded === section ? "rotate-180" : ""}`}
            />
          </button>
        ))}
      </div>
      {sections.map(([section]) => (
        <div
          key={section}
          id={`${id}-${section}-panel`}
          role="region"
          aria-labelledby={`${id}-${section}-trigger`}
          hidden={expanded !== section}
          className="border-t border-border p-3"
        >
          {panels[section].content}
        </div>
      ))}
    </div>
  );
}
