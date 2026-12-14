"use client";

import { Send, Square } from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent } from "react";
import { Button } from "@/components/ui/button";
import type { Project } from "@/types/api";

interface ChatComposerProps {
  projects: Project[];
  selectedProjectId: string;
  lockProjectSelection: boolean;
  isStreaming: boolean;
  onProjectChange: (projectId: string) => void;
  onSend: (message: string) => Promise<void>;
  onStop: () => void;
}

export function ChatComposer({
  projects,
  selectedProjectId,
  lockProjectSelection,
  isStreaming,
  onProjectChange,
  onSend,
  onStop,
}: ChatComposerProps) {
  const [draft, setDraft] = useState("");

  async function submitPrompt() {
    const trimmed = draft.trim();
    if (!trimmed || isStreaming) return;
    setDraft("");
    await onSend(trimmed);
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submitPrompt();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submitPrompt();
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <label htmlFor="workspace-project-scope" className="text-xs text-[var(--muted)]">
            Scope:
          </label>
          <select
            id="workspace-project-scope"
            disabled={lockProjectSelection || isStreaming}
            value={selectedProjectId}
            onChange={(e) => onProjectChange(e.target.value)}
            className="h-8 rounded-md border border-[var(--border)] bg-[var(--surface-elevated)] px-2.5 text-xs text-white disabled:opacity-70"
          >
            <option value="">All Knowledge Library</option>
            {projects.map((proj) => (
              <option key={proj.id} value={proj.id}>
                {proj.name}
              </option>
            ))}
          </select>
        </div>
        <span className="text-[11px] text-[var(--muted)]">
          Enter to send · Shift+Enter for newline
        </span>
      </div>

      <textarea
        id="chat-prompt-input"
        rows={3}
        placeholder="Ask about your projects, architecture notes, or uploaded documents..."
        value={draft}
        disabled={isStreaming}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={handleKeyDown}
        className="w-full resize-none rounded-lg border border-[var(--border)] bg-[var(--background)] p-3 text-sm text-white placeholder:text-[var(--muted)]/70 focus:outline-none focus:ring-2 focus:ring-blue-500/70 disabled:opacity-60"
      />

      <div className="flex justify-end gap-2">
        {isStreaming ? (
          <Button type="button" variant="secondary" size="sm" onClick={onStop}>
            <Square className="h-3.5 w-3.5" />
            Stop Stream
          </Button>
        ) : (
          <Button type="submit" size="sm" disabled={!draft.trim()}>
            <Send className="h-3.5 w-3.5" />
            Send Prompt
          </Button>
        )}
      </div>
    </form>
  );
}
