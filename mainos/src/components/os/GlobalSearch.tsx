import { useState, useEffect, useRef, useCallback } from "react";
import { useRouter } from "@tanstack/react-router";
import { documentNavigation } from "@/lib/document-navigation";
import {
  Search,
  Command,
  FileText,
  Bot,
  Users,
  FolderKanban,
  CheckSquare,
  Sparkles,
} from "lucide-react";
import { searchAPI, type SearchResult } from "@/lib/api/client";
import { cn } from "@/lib/utils";

export function GlobalSearch({ orgId }: { orgId: string }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<SearchResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [highlight, setHighlight] = useState(0);
  const ref = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const flatItems = useCallback(() => {
    if (!result) return [] as { label: string; type: string; onClick: () => void }[];
    const items: { label: string; type: string; onClick: () => void }[] = [];
    result.documents.slice(0, 3).forEach((d) =>
      items.push({
        label: d.title,
        type: "doc",
        onClick: () => {
          router.navigate(documentNavigation(d.id));
          setOpen(false);
        },
      }),
    );
    result.projects.slice(0, 3).forEach((p) =>
      items.push({
        label: `${p.code} · ${p.name}`,
        type: "project",
        onClick: () => router.navigate({ to: "/projects" }),
      }),
    );
    result.tasks.slice(0, 3).forEach((t) =>
      items.push({
        label: t.title,
        type: "task",
        onClick: () => router.navigate({ to: "/projects" }),
      }),
    );
    result.agents.slice(0, 3).forEach((a) =>
      items.push({
        label: a.name,
        type: "agent",
        onClick: () => router.navigate({ to: "/agents" }),
      }),
    );
    result.members.slice(0, 3).forEach((m) =>
      items.push({
        label: m.name,
        type: "member",
        onClick: () => router.navigate({ to: "/team" }),
      }),
    );
    return items;
  }, [result, router]);

  const goToFull = useCallback(() => {
    if (!query.trim()) return;
    router.navigate({ to: "/search", search: { q: query.trim() } });
    setOpen(false);
    setQuery("");
    setResult(null);
  }, [query, router]);

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen(true);
        setTimeout(() => inputRef.current?.focus(), 30);
      }
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, []);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  useEffect(() => {
    if (!open || !query.trim() || !orgId) {
      setResult(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      searchAPI
        .search(orgId, query.trim())
        .then((r) => {
          setResult(r);
          setHighlight(0);
        })
        .catch(() => setResult(null))
        .finally(() => setLoading(false));
    }, 250);
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [query, open, orgId]);

  const onKeyDown = (e: React.KeyboardEvent) => {
    const items = flatItems();
    if (e.key === "Enter") {
      if (items[highlight]) {
        items[highlight].onClick();
        setOpen(false);
        setQuery("");
        setResult(null);
      } else {
        goToFull();
      }
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setHighlight((h) => Math.min(items.length - 1, h + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setHighlight((h) => Math.max(0, h - 1));
    } else if (e.key === "Escape") {
      setOpen(false);
      setQuery("");
      setResult(null);
      (e.target as HTMLInputElement).blur();
    }
  };

  const items = flatItems();

  return (
    <div className="relative" ref={ref}>
      {open ? (
        <div className="w-[440px] max-w-[80vw]">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <input
              ref={inputRef}
              autoFocus
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setHighlight(0);
              }}
              onKeyDown={onKeyDown}
              placeholder="搜索企业知识、文档、成员、Agent…"
              className="h-9 w-full rounded-lg border border-ring bg-surface-2 pl-9 pr-12 text-[13px] outline-none focus:ring-2 focus:ring-ring/20"
            />
            <kbd className="absolute right-2.5 top-1/2 -translate-y-1/2 inline-flex items-center gap-1 rounded border border-border bg-background px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
              Esc
            </kbd>
          </div>

          {query.trim() && (
            <div className="absolute left-0 top-full mt-2 w-full overflow-hidden rounded-xl border border-border bg-card shadow-elevated z-50">
              {loading ? (
                <div className="px-4 py-6 text-center text-[12px] text-muted-foreground">
                  搜索中...
                </div>
              ) : items.length === 0 ? (
                <div className="px-4 py-6 text-center text-[12px] text-muted-foreground">
                  未找到相关结果
                </div>
              ) : (
                <div className="max-h-[420px] overflow-y-auto py-1">
                  {items.map((item, i) => {
                    const Icon =
                      item.type === "doc"
                        ? FileText
                        : item.type === "project"
                          ? FolderKanban
                          : item.type === "task"
                            ? CheckSquare
                            : item.type === "agent"
                              ? Bot
                              : Users;
                    return (
                      <button
                        key={`${item.type}-${item.label}-${i}`}
                        onMouseEnter={() => setHighlight(i)}
                        onClick={() => {
                          item.onClick();
                          setOpen(false);
                          setQuery("");
                          setResult(null);
                        }}
                        className={cn(
                          "w-full flex items-center gap-3 px-4 py-2.5 text-left transition",
                          i === highlight ? "bg-surface-2/60" : "hover:bg-surface-2/40",
                        )}
                      >
                        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-gold/10 text-gold">
                          <Icon className="h-3.5 w-3.5" />
                        </span>
                        <span className="text-[13px] font-medium text-foreground truncate">
                          {item.label}
                        </span>
                        <span className="ml-auto shrink-0 rounded-full bg-muted px-2 py-0.5 text-[10px] text-muted-foreground">
                          {item.type}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
              <button
                onClick={goToFull}
                className="w-full border-t border-border px-4 py-2.5 text-left text-[12px] font-medium text-gold hover:bg-surface-2/40 transition flex items-center gap-2"
              >
                <Sparkles className="h-3.5 w-3.5" />
                查看全部「{query}」搜索结果
              </button>
            </div>
          )}
        </div>
      ) : (
        <button
          onClick={() => setOpen(true)}
          className="relative w-[440px] max-w-[80vw] h-9 rounded-lg border border-border bg-surface-2 flex items-center pl-9 pr-16 text-[13px] text-muted-foreground hover:border-border-strong transition cursor-text"
        >
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2" />
          <span>搜索企业知识、文档、成员、Agent…</span>
          <kbd className="absolute right-2.5 top-1/2 -translate-y-1/2 inline-flex items-center gap-1 rounded border border-border bg-background px-1.5 py-0.5 text-[10px] font-medium">
            <Command className="h-3 w-3" /> K
          </kbd>
        </button>
      )}
    </div>
  );
}
