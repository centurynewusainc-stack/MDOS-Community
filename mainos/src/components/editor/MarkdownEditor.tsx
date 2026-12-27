import { useEffect, useRef, useState } from "react";
import { useEditor, EditorContent, type Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { Underline as UnderlineMark } from "@tiptap/extension-underline";
import { Markdown } from "@tiptap/markdown";
import Highlight from "@tiptap/extension-highlight";
import Image from "@tiptap/extension-image";
import { TableKit } from "@tiptap/extension-table";
import TaskList from "@tiptap/extension-task-list";
import TaskItem from "@tiptap/extension-task-item";
import Placeholder from "@tiptap/extension-placeholder";
import { cn } from "@/lib/utils";
import {
  Bold,
  Italic,
  Underline,
  Strikethrough,
  Highlighter,
  List,
  ListOrdered,
  ListChecks,
  Quote,
  Code,
  Braces,
  Table,
  Link as LinkIcon,
  Image as ImageIcon,
  Minus,
  Undo2,
  Redo2,
  FileCode,
  FileText,
  ArrowDown,
  ArrowRight,
  Rows2,
  Columns2,
  Trash2,
} from "lucide-react";

type Props = {
  content: string;
  onChange: (markdown: string) => void;
  readOnly?: boolean;
};

const MarkdownUnderline = UnderlineMark.extend({
  renderMarkdown(node, helpers) {
    return `<u>${helpers.renderChildren(node)}</u>`;
  },
});

export function MarkdownEditor({ content, onChange, readOnly = false }: Props) {
  const [sourceMode, setSourceMode] = useState(false);
  const prevModeRef = useRef<"wysiwyg" | "source">("wysiwyg");

  const editor = useEditor({
    immediatelyRender: false,
    editable: !readOnly,
    contentType: "markdown",
    content,
    extensions: [
      StarterKit.configure({ underline: false }),
      MarkdownUnderline,
      Highlight,
      Image.configure({ inline: false, allowBase64: true }),
      TableKit.configure({ table: { resizable: true } }),
      TaskList,
      TaskItem.configure({ nested: true }),
      Placeholder.configure({
        placeholder: "开始编写 Markdown...",
        emptyEditorClass: "is-editor-empty",
      }),
      Markdown,
    ],
    onUpdate: ({ editor }) => {
      onChange(editor.getMarkdown());
    },
  });

  useEffect(() => {
    if (!editor) return;
    if (prevModeRef.current === "source" && !sourceMode) {
      editor.commands.setContent(content, { contentType: "markdown" });
    }
    prevModeRef.current = sourceMode ? "source" : "wysiwyg";
  }, [sourceMode, content, editor]);

  if (!editor) {
    return null;
  }

  const headingLevel = editor.isActive("heading")
    ? (editor.getAttributes("heading").level as number)
    : 0;
  const inTable = editor.isActive("table");
  const active = !readOnly && !sourceMode;

  return (
    <div className="md-editor overflow-hidden rounded-lg border border-border bg-card shadow-card">
      <div className="flex flex-wrap items-center gap-y-1 border-b border-border bg-surface-2/50 px-2 py-1.5">
        <div
          className={cn(
            "flex items-center gap-0.5 flex-wrap",
            !active && "pointer-events-none opacity-40",
          )}
        >
          <div className="flex items-center gap-0.5 mr-1">
            <select
              value={headingLevel}
              onChange={(e) => {
                const level = Number(e.target.value);
                const chain = editor.chain().focus();
                if (level === 0) chain.setParagraph().run();
                else chain.toggleHeading({ level: level as 1 | 2 | 3 | 4 }).run();
              }}
              className="h-7 rounded-md border border-border bg-background px-2 text-[12px] text-foreground outline-none focus:border-primary"
            >
              <option value={0}>正文</option>
              <option value={1}>标题 1</option>
              <option value={2}>标题 2</option>
              <option value={3}>标题 3</option>
              <option value={4}>标题 4</option>
            </select>
          </div>

          <Divider />

          <ToolbarBtn
            title="加粗"
            active={editor.isActive("bold")}
            onClick={() => editor.chain().focus().toggleBold().run()}
          >
            <Bold className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="斜体"
            active={editor.isActive("italic")}
            onClick={() => editor.chain().focus().toggleItalic().run()}
          >
            <Italic className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="下划线"
            active={editor.isActive("underline")}
            onClick={() => editor.chain().focus().toggleUnderline().run()}
          >
            <Underline className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="删除线"
            active={editor.isActive("strike")}
            onClick={() => editor.chain().focus().toggleStrike().run()}
          >
            <Strikethrough className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="高亮"
            active={editor.isActive("highlight")}
            onClick={() => editor.chain().focus().toggleHighlight().run()}
          >
            <Highlighter className="h-4 w-4" />
          </ToolbarBtn>

          <Divider />

          <ToolbarBtn
            title="无序列表"
            active={editor.isActive("bulletList")}
            onClick={() => editor.chain().focus().toggleBulletList().run()}
          >
            <List className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="有序列表"
            active={editor.isActive("orderedList")}
            onClick={() => editor.chain().focus().toggleOrderedList().run()}
          >
            <ListOrdered className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="任务列表"
            active={editor.isActive("taskList")}
            onClick={() => editor.chain().focus().toggleTaskList().run()}
          >
            <ListChecks className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="引用"
            active={editor.isActive("blockquote")}
            onClick={() => editor.chain().focus().toggleBlockquote().run()}
          >
            <Quote className="h-4 w-4" />
          </ToolbarBtn>

          <Divider />

          <ToolbarBtn
            title="行内代码"
            active={editor.isActive("code")}
            onClick={() => editor.chain().focus().toggleCode().run()}
          >
            <Code className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="代码块"
            active={editor.isActive("codeBlock")}
            onClick={() => editor.chain().focus().toggleCodeBlock().run()}
          >
            <Braces className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="插入表格"
            active={inTable}
            onClick={() =>
              editor.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()
            }
          >
            <Table className="h-4 w-4" />
          </ToolbarBtn>

          {inTable && (
            <>
              <Divider />
              <ToolbarBtn
                title="下方插入行"
                onClick={() => editor.chain().focus().addRowAfter().run()}
              >
                <ArrowDown className="h-4 w-4" />
              </ToolbarBtn>
              <ToolbarBtn
                title="右侧插入列"
                onClick={() => editor.chain().focus().addColumnAfter().run()}
              >
                <ArrowRight className="h-4 w-4" />
              </ToolbarBtn>
              <ToolbarBtn
                title="删除当前行"
                onClick={() => editor.chain().focus().deleteRow().run()}
              >
                <Rows2 className="h-4 w-4" />
              </ToolbarBtn>
              <ToolbarBtn
                title="删除当前列"
                onClick={() => editor.chain().focus().deleteColumn().run()}
              >
                <Columns2 className="h-4 w-4" />
              </ToolbarBtn>
              <ToolbarBtn
                title="删除表格"
                onClick={() => editor.chain().focus().deleteTable().run()}
              >
                <Trash2 className="h-4 w-4" />
              </ToolbarBtn>
            </>
          )}

          <Divider />

          <ToolbarBtn
            title="插入链接"
            active={editor.isActive("link")}
            onClick={() => {
              const url = window.prompt("链接地址");
              if (url === null) return;
              if (url === "") {
                editor.chain().focus().unsetLink().run();
                return;
              }
              editor.chain().focus().extendMarkRange("link").setLink({ href: url }).run();
            }}
          >
            <LinkIcon className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="插入图片"
            onClick={() => {
              const url = window.prompt("图片地址");
              if (url) editor.chain().focus().setImage({ src: url }).run();
            }}
          >
            <ImageIcon className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="分隔线"
            onClick={() => editor.chain().focus().setHorizontalRule().run()}
          >
            <Minus className="h-4 w-4" />
          </ToolbarBtn>

          <Divider />

          <ToolbarBtn
            title="撤销"
            disabled={!editor.can().chain().focus().undo().run()}
            onClick={() => editor.chain().focus().undo().run()}
          >
            <Undo2 className="h-4 w-4" />
          </ToolbarBtn>
          <ToolbarBtn
            title="重做"
            disabled={!editor.can().chain().focus().redo().run()}
            onClick={() => editor.chain().focus().redo().run()}
          >
            <Redo2 className="h-4 w-4" />
          </ToolbarBtn>
        </div>

        <div className="ml-auto flex items-center gap-2 pl-2">
          <span className="text-[11.5px] text-muted-foreground tabular-nums">
            {content.length} 字符
          </span>
          <button
            onClick={() => setSourceMode((m) => !m)}
            className={cn(
              "inline-flex h-7 items-center gap-1 rounded-md px-2 text-[11.5px] font-medium transition",
              sourceMode
                ? "bg-primary text-primary-foreground"
                : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
            )}
            title={sourceMode ? "切换到所见即所得" : "切换到 Markdown 源码"}
          >
            {sourceMode ? (
              <FileText className="h-3.5 w-3.5" />
            ) : (
              <FileCode className="h-3.5 w-3.5" />
            )}
            {sourceMode ? "可视化" : "源码"}
          </button>
        </div>
      </div>

      {sourceMode ? (
        <textarea
          value={content}
          onChange={(e) => onChange(e.target.value)}
          readOnly={readOnly}
          className="w-full min-h-[600px] resize-y bg-transparent p-5 font-mono text-[13px] leading-relaxed text-foreground outline-none"
          placeholder="开始编写 Markdown..."
        />
      ) : (
        <EditorContent editor={editor} className="prose-doc text-[15px]" />
      )}
    </div>
  );
}

function Divider() {
  return <div className="mx-1 h-5 w-px shrink-0 bg-border" />;
}

function ToolbarBtn({
  title,
  active,
  disabled,
  onClick,
  children,
}: {
  title: string;
  active?: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      title={title}
      disabled={disabled}
      onMouseDown={(e) => e.preventDefault()}
      onClick={onClick}
      className={cn(
        "flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition hover:bg-background hover:text-foreground disabled:cursor-not-allowed disabled:opacity-30",
        active && "bg-primary/10 text-primary",
      )}
    >
      {children}
    </button>
  );
}
