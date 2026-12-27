import { useState, useEffect, useCallback, useRef } from "react";
import { useAuth } from "@/lib/auth/AuthProvider";
import { commentAPI, type Comment, API_BASE } from "@/lib/api/client";
import { cn } from "@/lib/utils";
import { MessageSquare, Reply, ThumbsUp, AtSign, Send, MoreHorizontal, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Markdown } from "@/components/ui/Markdown";
import { mergeCommentById, mergeCommentList, removeCommentById } from "./comment-state";

interface CommentSectionProps {
  docId: string;
  orgId: string;
}

export function CommentSection({ docId, orgId }: CommentSectionProps) {
  const { user, permissions } = useAuth();
  const canWrite = permissions?.can_write !== false;
  const [comments, setComments] = useState<Comment[]>([]);
  const [members, setMembers] = useState<{ id: string; name: string; email: string }[]>([]);
  const [newComment, setNewComment] = useState("");
  const [replyingTo, setReplyingTo] = useState<string | null>(null);
  const [replyContent, setReplyContent] = useState("");
  const [showMentions, setShowMentions] = useState(false);
  const [mentionQuery, setMentionQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [replySubmitting, setReplySubmitting] = useState(false);
  const [deletingIds, setDeletingIds] = useState<Set<string>>(new Set());

  const mergeComment = useCallback((c: Comment) => {
    setComments((current) => mergeCommentById(current, c));
  }, []);

  const removeComment = useCallback((commentId: string) => {
    setComments((current) => removeCommentById(current, commentId));
  }, []);

  useEffect(() => {
    let disposed = false;
    Promise.all([commentAPI.list(docId, orgId), commentAPI.members(orgId)])
      .then(([c, m]) => {
        if (disposed) return;
        setComments((current) => mergeCommentList(current, c));
        setMembers(m);
      })
      .catch(console.error)
      .finally(() => {
        if (!disposed) setLoading(false);
      });

    let es: EventSource | null = null;
    commentAPI
      .streamTicket(docId, orgId)
      .then(({ ticket }) => {
        if (disposed) return;
        es = new EventSource(
          `${API_BASE}/comments/stream/${docId}?org_id=${orgId}&ticket=${encodeURIComponent(ticket)}`,
        );
        es.addEventListener("comment", (e) => {
          if (disposed) return;
          try {
            const data = JSON.parse((e as MessageEvent).data);
            if (data.event === "create" && data.comment) mergeComment(data.comment as Comment);
            else if (data.event === "delete" && data.comment_id)
              removeComment(data.comment_id as string);
          } catch {
            /* ignore malformed payload */
          }
        });
      })
      .catch(() => undefined);
    return () => {
      disposed = true;
      es?.close();
    };
  }, [docId, orgId, mergeComment, removeComment]);

  const handleSubmit = async () => {
    if (!newComment.trim() || submitting) return;
    setSubmitting(true);
    try {
      const mentions = extractMentions(newComment);
      const comment = await commentAPI.create(docId, orgId, {
        content: newComment,
        mentions,
      });
      mergeComment(comment);
      setNewComment("");
      toast.success("评论已发布");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "评论失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleReply = async (parentId: string) => {
    if (!replyContent.trim() || replySubmitting) return;
    setReplySubmitting(true);
    try {
      const mentions = extractMentions(replyContent);
      const reply = await commentAPI.create(docId, orgId, {
        content: replyContent,
        parent_id: parentId,
        mentions,
      });
      mergeComment(reply);
      setReplyingTo(null);
      setReplyContent("");
      toast.success("回复已发布");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "回复失败");
    } finally {
      setReplySubmitting(false);
    }
  };

  const handleDelete = async (commentId: string) => {
    if (deletingIds.has(commentId)) return;
    setDeletingIds((current) => new Set(current).add(commentId));
    try {
      await commentAPI.delete(commentId, orgId);
      removeComment(commentId);
      toast.success("评论已删除");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "删除失败");
    } finally {
      setDeletingIds((current) => {
        const next = new Set(current);
        next.delete(commentId);
        return next;
      });
    }
  };

  const extractMentions = (text: string): string[] => {
    const matches = text.match(/@(\w+)/g);
    return matches ? matches.map((m) => m.slice(1)) : [];
  };

  const filteredMembers = mentionQuery
    ? members.filter((m) => m.name.toLowerCase().includes(mentionQuery.toLowerCase()))
    : members;

  const insertMention = (name: string) => {
    setNewComment((prev) => prev + `@${name} `);
    setShowMentions(false);
    setMentionQuery("");
  };

  const timeAgo = (dateStr: string) => {
    const date = new Date(dateStr);
    const now = new Date();
    const diff = Math.floor((now.getTime() - date.getTime()) / 1000);
    if (diff < 60) return "刚刚";
    if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
    if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
    return `${Math.floor(diff / 86400)} 天前`;
  };

  if (loading) {
    return (
      <div className="mt-14 border-t border-border pt-6">
        <div className="text-sm text-muted-foreground">加载评论中...</div>
      </div>
    );
  }

  return (
    <div className="mt-14 border-t border-border pt-6">
      <div className="flex items-center gap-2 text-[13px] font-medium text-foreground mb-4">
        <MessageSquare className="h-4 w-4 text-gold" />
        团队协作
        <span className="text-muted-foreground font-normal">· {comments.length} 条评论</span>
      </div>

      {/* New comment */}
      {canWrite ? (
        <div className="mb-6 space-y-2">
          <div className="relative">
            <textarea
              value={newComment}
              onChange={(e) => {
                setNewComment(e.target.value);
                const match = e.target.value.match(/@(\w*)$/);
                if (match) {
                  setShowMentions(true);
                  setMentionQuery(match[1]);
                } else {
                  setShowMentions(false);
                }
              }}
              placeholder="添加评论... 使用 @ 提及成员"
              className="w-full min-h-[80px] rounded-lg border border-border bg-surface-2/40 px-3 py-2 text-[13px] outline-none focus:border-primary resize-y"
            />
            {showMentions && filteredMembers.length > 0 && (
              <div className="absolute bottom-full left-0 right-0 mb-1 rounded-lg border border-border bg-card shadow-lg max-h-[200px] overflow-y-auto z-10">
                {filteredMembers.map((m) => (
                  <button
                    key={m.id}
                    onClick={() => insertMention(m.name)}
                    className="w-full flex items-center gap-2 px-3 py-2 text-left hover:bg-muted transition"
                  >
                    <AtSign className="h-3.5 w-3.5 text-muted-foreground" />
                    <span className="text-[13px]">{m.name}</span>
                    <span className="text-[11px] text-muted-foreground ml-auto">{m.email}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <div className="flex justify-end">
            <button
              onClick={handleSubmit}
              disabled={!newComment.trim() || submitting}
              className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-[12px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              {submitting ? "发布中…" : "发布评论"}
            </button>
          </div>
        </div>
      ) : (
        <div className="mb-6 rounded-lg border border-border bg-surface-2/40 px-3 py-2.5 text-[12px] text-muted-foreground">
          只读模式，无法发表评论
        </div>
      )}

      {/* Comments list */}
      <div className="space-y-4">
        {comments.map((comment) => (
          <CommentItem
            key={comment.id}
            comment={comment}
            replyingTo={replyingTo}
            setReplyingTo={setReplyingTo}
            replyContent={replyContent}
            setReplyContent={setReplyContent}
            onReply={handleReply}
            onDelete={handleDelete}
            timeAgo={timeAgo}
            currentUserId={user?.id}
            replySubmitting={replySubmitting}
            deletingIds={deletingIds}
          />
        ))}
        {comments.length === 0 && (
          <div className="text-center py-8 text-[13px] text-muted-foreground">
            暂无评论，成为第一个评论的人吧
          </div>
        )}
      </div>
    </div>
  );
}

interface CommentItemProps {
  comment: Comment;
  replyingTo: string | null;
  setReplyingTo: (id: string | null) => void;
  replyContent: string;
  setReplyContent: (content: string) => void;
  onReply: (parentId: string) => void;
  onDelete: (commentId: string) => void;
  timeAgo: (dateStr: string) => string;
  currentUserId?: string;
  replySubmitting: boolean;
  deletingIds: Set<string>;
}

function CommentItem({
  comment,
  replyingTo,
  setReplyingTo,
  replyContent,
  setReplyContent,
  onReply,
  onDelete,
  timeAgo,
  currentUserId,
  replySubmitting,
  deletingIds,
}: CommentItemProps) {
  const initials = comment.user_name
    ? comment.user_name
        .split(" ")
        .map((n) => n[0])
        .join("")
        .toUpperCase()
        .slice(0, 2)
    : "?";

  return (
    <div className="space-y-3">
      <div className="flex gap-3">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[image:var(--gradient-executive)] text-[11px] font-semibold text-white">
          {initials}
        </div>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-[13px] font-medium text-foreground">
              {comment.user_name || "Unknown"}
            </span>
            <span className="text-[11px] text-muted-foreground">{timeAgo(comment.created_at)}</span>
            {comment.mentions.length > 0 && (
              <span className="text-[11px] text-primary">@{comment.mentions.join(", @")}</span>
            )}
          </div>
          <Markdown content={comment.content} compact className="mt-1" />
          <div className="mt-2 flex items-center gap-3 text-[11px] text-muted-foreground">
            <button
              onClick={() => setReplyingTo(replyingTo === comment.id ? null : comment.id)}
              className="flex items-center gap-1 hover:text-foreground transition"
            >
              <Reply className="h-3 w-3" />
              回复
            </button>
            <button className="flex items-center gap-1 hover:text-foreground transition">
              <ThumbsUp className="h-3 w-3" />赞
            </button>
            {comment.user_id === currentUserId && (
              <button
                onClick={() => onDelete(comment.id)}
                disabled={deletingIds.has(comment.id)}
                className="flex items-center gap-1 hover:text-destructive transition ml-auto"
              >
                <Trash2 className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Reply input */}
      {replyingTo === comment.id && (
        <div className="ml-11 space-y-2">
          <textarea
            value={replyContent}
            onChange={(e) => setReplyContent(e.target.value)}
            placeholder={`回复 ${comment.user_name}...`}
            className="w-full min-h-[60px] rounded-lg border border-border bg-surface-2/40 px-3 py-2 text-[13px] outline-none focus:border-primary resize-y"
          />
          <div className="flex gap-2 justify-end">
            <button
              onClick={() => setReplyingTo(null)}
              className="px-3 py-1.5 rounded-md border border-border text-[12px] hover:bg-muted"
            >
              取消
            </button>
            <button
              onClick={() => onReply(comment.id)}
              disabled={!replyContent.trim() || replySubmitting}
              className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-[12px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              {replySubmitting ? "回复中…" : "回复"}
            </button>
          </div>
        </div>
      )}

      {/* Replies */}
      {comment.replies.length > 0 && (
        <div className="ml-11 space-y-3 border-l-2 border-border pl-4">
          {comment.replies.map((reply) => (
            <CommentItem
              key={reply.id}
              comment={reply}
              replyingTo={replyingTo}
              setReplyingTo={setReplyingTo}
              replyContent={replyContent}
              setReplyContent={setReplyContent}
              onReply={onReply}
              onDelete={onDelete}
              timeAgo={timeAgo}
              currentUserId={currentUserId}
              replySubmitting={replySubmitting}
              deletingIds={deletingIds}
            />
          ))}
        </div>
      )}
    </div>
  );
}
