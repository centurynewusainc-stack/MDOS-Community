import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import type { Member, Project, TaskDraftInput, WorkSecretaryAction } from "@/lib/api/client";

export function TaskDraftDialog({
  action,
  projects,
  members,
  open,
  busy,
  onOpenChange,
  onSubmit,
}: {
  action: WorkSecretaryAction | null;
  projects: Project[];
  members: Member[];
  open: boolean;
  busy: boolean;
  onOpenChange: (open: boolean) => void;
  onSubmit: (input: TaskDraftInput) => void;
}) {
  const [projectId, setProjectId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [assignee, setAssignee] = useState("unassigned");
  const [dueDate, setDueDate] = useState("");
  const [selectedEvidence, setSelectedEvidence] = useState<string[]>([]);

  useEffect(() => {
    if (!action || !open) return;
    setProjectId(projects[0]?.id ?? "");
    setTitle(action.title);
    setDescription(action.description ?? "");
    setAssignee("unassigned");
    setDueDate(action.deadline?.slice(0, 10) ?? "");
    setSelectedEvidence(action.evidence.map((item) => item.memory_evidence_id));
  }, [action, open, projects]);

  const valid = Boolean(projectId && title.trim() && selectedEvidence.length);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>确认站内任务草稿</DialogTitle>
          <DialogDescription>
            确认后只会创建 MDOS 项目任务，不会发送邮件或修改日历、提醒事项。
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4 py-2 sm:grid-cols-2">
          <label className="space-y-1.5 text-sm">
            <span className="font-medium">项目</span>
            <Select value={projectId} onValueChange={setProjectId}>
              <SelectTrigger aria-label="任务项目">
                <SelectValue placeholder="选择项目" />
              </SelectTrigger>
              <SelectContent>
                {projects.map((project) => (
                  <SelectItem key={project.id} value={project.id}>
                    {project.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </label>
          <label className="space-y-1.5 text-sm">
            <span className="font-medium">负责人</span>
            <Select value={assignee} onValueChange={setAssignee}>
              <SelectTrigger aria-label="任务负责人">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="unassigned">暂不分配</SelectItem>
                {members.map((member) => (
                  <SelectItem key={member.user_id} value={member.user_id}>
                    {member.full_name || member.email || member.user_id}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </label>
          <label className="space-y-1.5 text-sm sm:col-span-2">
            <span className="font-medium">标题</span>
            <Input value={title} onChange={(event) => setTitle(event.target.value)} />
          </label>
          <label className="space-y-1.5 text-sm sm:col-span-2">
            <span className="font-medium">说明</span>
            <Textarea
              value={description}
              onChange={(event) => setDescription(event.target.value)}
            />
          </label>
          <label className="space-y-1.5 text-sm">
            <span className="font-medium">截止日期</span>
            <Input
              type="date"
              value={dueDate}
              onChange={(event) => setDueDate(event.target.value)}
            />
          </label>
          <fieldset className="space-y-2 text-sm sm:col-span-2">
            <legend className="font-medium">随任务保留的证据</legend>
            {action?.evidence.map((evidence) => (
              <label
                key={evidence.memory_evidence_id}
                className="flex items-start gap-2 rounded-lg border p-3"
              >
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={selectedEvidence.includes(evidence.memory_evidence_id)}
                  onChange={(event) =>
                    setSelectedEvidence((current) =>
                      event.target.checked
                        ? [...current, evidence.memory_evidence_id]
                        : current.filter((id) => id !== evidence.memory_evidence_id),
                    )
                  }
                />
                <span>
                  <strong>{evidence.document_title}</strong>
                  <span className="mt-1 block text-xs text-muted-foreground">
                    {evidence.source_quote}
                  </span>
                </span>
              </label>
            ))}
          </fieldset>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            disabled={!valid || busy}
            onClick={() =>
              action &&
              onSubmit({
                project_id: projectId,
                title: title.trim(),
                description: description || null,
                assignee_user_id: assignee === "unassigned" ? null : assignee,
                due_date: dueDate || null,
                selected_evidence_ids: selectedEvidence,
              })
            }
          >
            {busy ? "创建中…" : "创建任务草稿"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
