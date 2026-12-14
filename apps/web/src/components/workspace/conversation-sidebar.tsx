"use client";

import { MessageSquarePlus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { conversationsApi } from "@/lib/api-client";
import { cn } from "@/lib/cn";
import type { ConversationItem, Project } from "@/types/api";

interface ConversationSidebarProps {
  conversations: ConversationItem[];
  projects: Project[];
  selectedConversationId: string | null;
  onSelectConversation: (conversationId: string) => void;
  onNewChat: () => void;
  onDeleted: (deletedId: string) => void;
}

export function ConversationSidebar({
  conversations,
  projects,
  selectedConversationId,
  onSelectConversation,
  onNewChat,
  onDeleted,
}: ConversationSidebarProps) {
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const projectMap = new Map(projects.map((p) => [p.id, p.name]));

  async function handleDelete(conv: ConversationItem) {
    setDeletingId(conv.id);
    try {
      await conversationsApi.remove(conv.id);
      onDeleted(conv.id);
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <Card className="flex flex-col">
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <div>
          <CardTitle>Conversations</CardTitle>
          <CardDescription>Persisted workspace threads</CardDescription>
        </div>
        <Button type="button" size="sm" onClick={onNewChat}>
          <MessageSquarePlus className="h-3.5 w-3.5" />
          New Chat
        </Button>
      </CardHeader>

      <CardContent className="max-h-[540px] space-y-1.5 overflow-y-auto">
        {conversations.length === 0 ? (
          <p className="py-4 text-center text-xs text-[var(--muted)]">
            No conversations yet. Start a prompt on the right.
          </p>
        ) : (
          conversations.map((conv) => {
            const isSelected = conv.id === selectedConversationId;
            return (
              <div
                key={conv.id}
                className={cn(
                  "group flex items-center justify-between rounded-lg px-3 py-2 text-sm transition-colors",
                  isSelected
                    ? "bg-blue-600/15 text-blue-300"
                    : "text-[var(--muted)] hover:bg-white/5 hover:text-white",
                )}
              >
                <button
                  type="button"
                  onClick={() => onSelectConversation(conv.id)}
                  className="min-w-0 flex-1 text-left"
                >
                  <p className="truncate font-medium">{conv.title}</p>
                  <p className="truncate text-[11px] opacity-75">
                    {conv.message_count} msgs
                    {conv.project_id && projectMap.has(conv.project_id)
                      ? ` · ${projectMap.get(conv.project_id)}`
                      : ""}
                  </p>
                </button>
                <button
                  type="button"
                  disabled={deletingId === conv.id}
                  onClick={() => handleDelete(conv)}
                  aria-label={`Delete conversation ${conv.title}`}
                  className="ml-2 rounded p-1 text-[var(--muted)] opacity-70 hover:bg-red-500/15 hover:text-red-300 hover:opacity-100"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            );
          })
        )}
      </CardContent>
    </Card>
  );
}
