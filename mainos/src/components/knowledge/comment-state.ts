import type { Comment } from "../../lib/api/client.ts";

function findComment(tree: Comment[], id: string): Comment | null {
  for (const item of tree) {
    if (item.id === id) return item;
    const nested = findComment(item.replies, id);
    if (nested) return nested;
  }
  return null;
}

export function removeCommentById(tree: Comment[], id: string): Comment[] {
  return tree
    .filter((item) => item.id !== id)
    .map((item) => ({ ...item, replies: removeCommentById(item.replies, id) }));
}

function attachReply(tree: Comment[], parentId: string, reply: Comment): [Comment[], boolean] {
  let attached = false;
  const next = tree.map((item) => {
    if (item.id === parentId) {
      attached = true;
      return { ...item, replies: [...item.replies, reply] };
    }
    const [replies, nestedAttached] = attachReply(item.replies, parentId, reply);
    if (nestedAttached) attached = true;
    return nestedAttached ? { ...item, replies } : item;
  });
  return [next, attached];
}

function flattenComments(tree: Comment[]): Comment[] {
  return tree.flatMap((item) => [item, ...flattenComments(item.replies)]);
}

export function mergeCommentById(tree: Comment[], incoming: Comment): Comment[] {
  const existing = findComment(tree, incoming.id);
  const mergedReplies = mergeCommentList(existing?.replies ?? [], incoming.replies ?? []);
  const merged = { ...existing, ...incoming, replies: mergedReplies } as Comment;
  const withoutExisting = removeCommentById(tree, incoming.id);
  if (merged.parent_id) {
    const [attached, foundParent] = attachReply(withoutExisting, merged.parent_id, merged);
    if (foundParent) return attached;
  }
  return [...withoutExisting, merged];
}

export function mergeCommentList(current: Comment[], incoming: Comment[]): Comment[] {
  return flattenComments(incoming).reduce(mergeCommentById, current);
}
