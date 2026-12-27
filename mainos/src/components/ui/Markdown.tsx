import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeRaw from "rehype-raw";
import { cn } from "@/lib/utils";

/**
 * Shared Markdown renderer. Renders markdown content as formatted UI instead
 * of raw source. Reuses react-markdown + remark-gfm + rehype-raw (already
 * used by the knowledge base) and the prose-doc stylesheet.
 */
export function Markdown({
  content,
  className,
  compact = false,
}: {
  content?: string | null;
  className?: string;
  /** smaller font, suited for chat bubbles / cards / notifications */
  compact?: boolean;
}) {
  return (
    <div className={cn("markdown-body prose-doc", compact && "prose-compact", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeRaw]}>
        {content || ""}
      </ReactMarkdown>
    </div>
  );
}
